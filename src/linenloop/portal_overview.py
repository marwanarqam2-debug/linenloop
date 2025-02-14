"""Portal overview: is a customer's portal actually usable?

One read that joins the round together -- accounts by status and
role, whether an ordering rule and an approval policy are in force
on the as-of date, orders by status with pending value, overdue
approval steps, the latest published SLA pack, and queued
notifications -- and names the gaps that would stop self-service
working: no active account, nobody who can order, nobody who can
approve, no rule in force. ``ready`` is false while any gap
stands, which the CLI turns into exit 1.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import StateError
from linenloop.portal_approvals import pending_approvals
from linenloop.portal_common import customer_row
from linenloop.portal_delegations import resolve_policy
from linenloop.portal_rules import resolve_rule


def portal_overview(db: Database, customer_code: str, as_of: str) -> dict[str, object]:
    as_of_day = v.parse_date(as_of, "as of")
    customer = customer_row(db, customer_code)
    customer_id = int(customer["id"])
    accounts = db.query(
        "SELECT status, role, COUNT(*) AS n FROM portal_accounts"
        " WHERE customer_id = ? GROUP BY status, role ORDER BY status, role",
        (customer_id,),
    )
    active = [row for row in accounts if row["status"] == "active"]
    active_count = sum(int(row["n"]) for row in active)
    orderers = sum(
        int(row["n"]) for row in active if row["role"] in ("orderer", "approver", "admin")
    )
    approvers = sum(int(row["n"]) for row in active if row["role"] in ("approver", "admin"))
    orders = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(total_cents), 0) AS cents"
        " FROM portal_orders WHERE customer_id = ? GROUP BY status ORDER BY status",
        (customer_id,),
    )
    pending = pending_approvals(db, customer_code, as_of)
    overdue = sum(1 for row in pending if row["overdue"])
    rule_code: str | None
    try:
        # Customer-wide scope only: a site- or contract-scoped rule
        # does not make the whole portal ready, and the overview
        # says which scope it checked.
        contract = db.query_one(
            "SELECT id FROM contracts WHERE customer_id = ? AND status = 'active'"
            " ORDER BY code LIMIT 1",
            (customer_id,),
        )
        rule_code = (
            str(resolve_rule(db, customer_id, None, int(contract["id"]), as_of_day)["code"])
            if contract
            else None
        )
    except StateError:
        rule_code = None
    policy = resolve_policy(db, customer_id, None, as_of_day)
    latest_pack = db.query_one(
        "SELECT code, period_start, period_end, otif_bps, target_bps, meets_target"
        " FROM portal_sla_packs WHERE customer_id = ? AND status = 'published'"
        " ORDER BY period_end DESC, code DESC LIMIT 1",
        (customer_id,),
    )
    queued = db.query_one(
        "SELECT COUNT(*) AS n FROM portal_notifications"
        " WHERE customer_id = ? AND status = 'queued'",
        (customer_id,),
    )
    gaps: list[str] = []
    if active_count == 0:
        gaps.append("no active portal account")
    if orderers == 0:
        gaps.append("no active account can place orders")
    if approvers == 0:
        gaps.append("no active account can approve orders")
    if rule_code is None:
        gaps.append("no customer-wide ordering rule in force")
    if overdue:
        gaps.append(f"{overdue} approval step(s) overdue")
    return {
        "customer_code": customer_code,
        "customer_status": customer["status"],
        "as_of": as_of_day.isoformat(),
        "ready": not gaps,
        "gaps": gaps,
        "accounts": accounts,
        "active_accounts": active_count,
        "orderers": orderers,
        "approvers": approvers,
        "rule_in_force": rule_code,
        "policy_in_force": policy["code"] if policy else None,
        "orders": orders,
        "pending_approvals": len(pending),
        "overdue_approvals": overdue,
        "latest_sla_pack": dict(latest_pack) if latest_pack else None,
        "queued_notifications": int(queued["n"]) if queued else 0,
    }
