"""Approval chains: thresholds, approver roles, delegation, escalation.

Policies and delegations live in
:mod:`linenloop.portal_delegations`. Submitting an order at
or below both thresholds, or with no policy in force, approves it
immediately and says so (``auto_approved``); above either, steps
are created in level order and decided strictly in order.

Segregation is absolute: the requester never decides their own
order, at any level, even as admin. Delegation lets a named
account decide with the delegator's role, inside its validity
window and value cap, for the same customer only; the step records
both names. Escalation raises an overdue step's required role one
rank and stamps it -- it does not decide anything by itself.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.portal_common import (
    ROLE_RANK,
    ROLES,
    audit,
    fetch_account,
    insert_child_row,
    require_access,
    require_active_account,
    role_at_least,
)
from linenloop.portal_delegations import resolve_policy
from linenloop.portal_orders import get_order

POLICY_STATUSES = ("active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"active": ("retired",), "retired": ()}

_SELECT = (
    "SELECT x.*, cu.code AS customer_code, s.code AS site_code"
    " FROM portal_approval_policies x JOIN customers cu ON cu.id = x.customer_id"
    " LEFT JOIN customer_sites s ON s.id = x.site_id"
)
_DELEGATION_SELECT = (
    "SELECT x.*, f.code AS from_account_code, t.code AS to_account_code,"
    " cu.code AS customer_code FROM portal_delegations x"
    " JOIN portal_accounts f ON f.id = x.from_account_id"
    " JOIN portal_accounts t ON t.id = x.to_account_id"
    " JOIN customers cu ON cu.id = x.customer_id"
)


@mutation
def submit_order(db: Database, actor: str, code: str, on: str) -> dict[str, object]:
    """Submit a draft: auto-approve under threshold, else build the chain."""
    order = get_order(db, code)
    if order["status"] != "draft":
        raise StateError(f"portal order {code} is {order['status']}, not draft")
    submitted = v.parse_date(on, "submitted on")
    placed_day = date.fromisoformat(str(order["placed_at"])[:10])
    if submitted < placed_day:
        raise ValidationError("submitted on must not be before the placement date")
    policy = resolve_policy(
        db,
        int(order["customer_id"]),
        int(order["site_id"]) if order["site_id"] is not None else None,
        submitted,
    )
    needs_chain = policy is not None and (
        int(order["total_cents"]) > int(policy["threshold_cents"])
        or int(order["total_pieces"]) > int(policy["threshold_pieces"])
    )
    if not needs_chain or policy is None:
        db.execute(
            "UPDATE portal_orders SET status = 'approved', auto_approved = 1,"
            " submitted_on = ?, decided_on = ? WHERE id = ?",
            (submitted.isoformat(), submitted.isoformat(), order["id"]),
        )
        audit(
            db,
            actor,
            "portal_order.submit",
            "portal_order",
            int(order["id"]),
            {"code": code, "auto_approved": True},
        )
        return get_order(db, code)
    due = submitted + timedelta(days=max(1, int(policy["escalation_hours"]) // 24))
    base_rank = ROLE_RANK[str(policy["required_role"])]
    for level in range(1, int(policy["levels"]) + 1):
        role = ROLES[min(base_rank + level - 2, len(ROLES) - 1)]
        insert_child_row(
            db,
            "portal_approval_steps",
            {
                "order_id": int(order["id"]),
                "level": level,
                "required_role": role,
                "status": "pending",
                "due_on": due.isoformat(),
            },
        )
    db.execute(
        "UPDATE portal_orders SET status = 'pending_approval', submitted_on = ? WHERE id = ?",
        (submitted.isoformat(), order["id"]),
    )
    audit(
        db,
        actor,
        "portal_order.submit",
        "portal_order",
        int(order["id"]),
        {"code": code, "policy": policy["code"], "levels": int(policy["levels"])},
    )
    return get_order(db, code)


def _delegation_for(
    db: Database, delegate: Row, required_role: str, order: dict[str, Any], on: date
) -> Row | None:
    rows = db.query(
        "SELECT d.*, f.code AS from_code, f.role AS from_role"
        " FROM portal_delegations d JOIN portal_accounts f ON f.id = d.from_account_id"
        " WHERE d.to_account_id = ? AND d.status = 'active'"
        " AND d.valid_from <= ? AND d.valid_to >= ? AND d.max_cents >= ?"
        " AND f.status = 'active' ORDER BY d.id",
        (delegate["id"], on.isoformat(), on.isoformat(), int(order["total_cents"])),
    )
    for row in rows:
        if ROLE_RANK[str(row["from_role"])] >= ROLE_RANK[required_role] and int(
            row["from_account_id"]
        ) != int(order["account_id"]):
            return row
    return None


@mutation
def decide_order(
    db: Database,
    actor: str,
    code: str,
    account_code: str,
    decision: str,
    on: str,
    note: str = "",
) -> dict[str, object]:
    """Approve or reject the lowest pending step of an order."""
    decision = v.require_choice(decision, ("approved", "rejected"), "decision")
    order = get_order(db, code)
    if order["status"] != "pending_approval":
        raise StateError(f"portal order {code} is {order['status']}, not pending approval")
    decider = require_active_account(db, account_code)
    if int(decider["customer_id"]) != int(order["customer_id"]):
        raise ConflictError(f"portal account {account_code} is another customer's")
    if int(decider["id"]) == int(order["account_id"]):
        raise StateError(
            f"portal account {account_code} requested order {code}; segregation forbids deciding it"
        )
    decided = v.parse_date(on, "decided on")
    if decided < date.fromisoformat(str(order["submitted_on"])):
        raise ValidationError("decided on must not be before submission")
    step = db.query_one(
        "SELECT * FROM portal_approval_steps WHERE order_id = ?"
        " AND status IN ('pending', 'escalated') ORDER BY level LIMIT 1",
        (order["id"],),
    )
    if step is None:
        raise StateError(f"portal order {code} has no pending approval step")
    site_id = int(order["site_id"]) if order["site_id"] is not None else None
    delegated_from = None
    if role_at_least(decider, str(step["required_role"])):
        require_access(db, decider, site_id, "approve", "approving orders")
    else:
        delegation = _delegation_for(db, decider, str(step["required_role"]), order, decided)
        if delegation is None:
            raise StateError(
                f"portal account {account_code} is a {decider['role']};"
                f" level {step['level']} needs {step['required_role']}"
                " or a live delegation covering it"
            )
        delegated_from = int(delegation["from_account_id"])
        delegator = fetch_account(db, str(delegation["from_code"]))
        require_access(db, delegator, site_id, "approve", "approving orders")
    db.execute(
        "UPDATE portal_approval_steps SET status = ?, decided_by_account_id = ?,"
        " delegated_from_account_id = ?, decided_on = ?, note = ? WHERE id = ?",
        (
            decision,
            int(decider["id"]),
            delegated_from,
            decided.isoformat(),
            v.optional_text(note, "note"),
            step["id"],
        ),
    )
    remaining = db.query_one(
        "SELECT COUNT(*) AS n FROM portal_approval_steps WHERE order_id = ?"
        " AND status IN ('pending', 'escalated')",
        (order["id"],),
    )
    if decision == "rejected":
        db.execute(
            "UPDATE portal_approval_steps SET status = 'skipped' WHERE order_id = ?"
            " AND status IN ('pending', 'escalated')",
            (order["id"],),
        )
        db.execute(
            "UPDATE portal_orders SET status = 'rejected', decided_on = ? WHERE id = ?",
            (decided.isoformat(), order["id"]),
        )
    elif remaining is not None and int(remaining["n"]) == 0:
        db.execute(
            "UPDATE portal_orders SET status = 'approved', decided_on = ? WHERE id = ?",
            (decided.isoformat(), order["id"]),
        )
    audit(
        db,
        actor,
        "portal_order.decide",
        "portal_order",
        int(order["id"]),
        {"code": code, "decision": decision, "by": account_code, "level": int(step["level"])},
    )
    return get_order(db, code)


def pending_approvals(
    db: Database, customer_code: str | None = None, as_of: str = "", limit: int = 500
) -> list[dict[str, object]]:
    """Pending steps with overdue flags against an explicit as-of date."""
    rows = db.query(
        "SELECT o.code AS order_code, cu.code AS customer_code,"
        " a.code AS requester, st.level, st.required_role, st.status,"
        " st.due_on, o.total_pieces, o.total_cents, o.delivery_on"
        " FROM portal_approval_steps st JOIN portal_orders o ON o.id = st.order_id"
        " JOIN customers cu ON cu.id = o.customer_id"
        " JOIN portal_accounts a ON a.id = o.account_id"
        " WHERE st.status IN ('pending', 'escalated')"
        " AND (? IS NULL OR cu.code = ?) ORDER BY st.due_on, o.code, st.level LIMIT ?",
        (customer_code, customer_code, v.require_int(limit, "limit", 1, 10000)),
    )
    as_of_day = v.parse_date(as_of, "as of") if as_of else None
    return [
        {
            **row,
            "overdue": bool(as_of_day and date.fromisoformat(str(row["due_on"])) < as_of_day),
        }
        for row in rows
    ]


@mutation
def escalate_overdue(db: Database, actor: str, as_of: str) -> dict[str, object]:
    """Raise the required role of every overdue pending step one rank."""
    as_of_day = v.parse_date(as_of, "as of")
    rows = db.query(
        "SELECT st.id, st.required_role, o.code AS order_code, st.level"
        " FROM portal_approval_steps st JOIN portal_orders o ON o.id = st.order_id"
        " WHERE st.status = 'pending' AND st.due_on < ? ORDER BY o.code, st.level",
        (as_of_day.isoformat(),),
    )
    escalated: list[dict[str, object]] = []
    for row in rows:
        rank = ROLE_RANK[str(row["required_role"])]
        raised = ROLES[min(rank, len(ROLES) - 1)]
        db.execute(
            "UPDATE portal_approval_steps SET status = 'escalated',"
            " required_role = ?, escalated_on = ? WHERE id = ?",
            (raised, as_of_day.isoformat(), row["id"]),
        )
        escalated.append(
            {
                "order_code": row["order_code"],
                "level": int(row["level"]),
                "from_role": row["required_role"],
                "to_role": raised,
            }
        )
    audit(
        db,
        actor,
        "portal_approval.escalate",
        "portal_approval_step",
        None,
        {"as_of": as_of, "escalated": len(escalated)},
    )
    return {"as_of": as_of, "escalated": escalated, "count": len(escalated)}
