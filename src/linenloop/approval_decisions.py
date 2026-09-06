"""Deciding approval requests: quorum, veto, outcome application.

Split from :mod:`linenloop.approvals` (requesting) at the seam
between asking and answering. Decisions accumulate until quorum
approves or any single rejection vetoes; when quorum approves,
the outcome is applied through the existing domain function,
never by editing the entity table here, and an application
failure is recorded rather than losing the decision.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import sod
from linenloop import validation as v
from linenloop.approvals import DECISIONS, get_request
from linenloop.credit import apply_recommended_limit
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.delegation import can_act_for
from linenloop.errors import ConflictError, LinenloopError, StateError
from linenloop.purchase_orders import approve_purchase_order
from linenloop.workflow_instances import actor_role


def _apply_outcome(db: Database, actor: str, request: Row) -> tuple[bool, str]:
    """Apply an approved outcome through the owning domain function."""
    kind = str(request["kind"])
    entity_code = str(request["entity_code"])
    try:
        if kind == "purchase":
            order = approve_purchase_order(db, actor, entity_code)
            return True, f"purchase order {entity_code} {order['status']}"
        if kind == "credit":
            applied = apply_recommended_limit(db, actor, entity_code)
            return True, (
                f"credit limit for {applied['customer_code']} set to"
                f" {applied['credit_limit_cents']} cents"
            )
        if kind == "contract":
            return False, (
                "recorded only: decide the renewal with its successor contract code to apply"
            )
        return False, "recorded only: general approvals apply no outcome"
    except LinenloopError as exc:
        return False, f"apply failed: {exc.message}"


@mutation
def decide(
    db: Database,
    actor: str,
    code: str,
    decision: str,
    note: str = "",
    on_behalf_of: str | None = None,
    decided_at: str | None = None,
) -> Row:
    request = get_request(db, code)
    decision = v.require_choice(decision, DECISIONS, "decision")
    if request["status"] != "pending":
        raise StateError(f"approval request {code} is already {request['status']}")
    moment = v.parse_moment(decided_at, "decided at") if decided_at else None
    moment_text = moment.isoformat(timespec="seconds") if moment else utc_now()
    decided_day = date.fromisoformat(moment_text[:10])
    if request["expires_on"] and decided_day > date.fromisoformat(str(request["expires_on"])):
        raise StateError(f"approval request {code} expired on {request['expires_on']}")
    if actor == request["requested_by"] and sod.strict_actor_mode(db):
        raise StateError("the requester cannot decide their own approval in strict mode")
    if db.query_one(
        "SELECT id FROM approval_decisions WHERE request_id = ? AND approver = ?",
        (request["id"], actor),
    ):
        raise ConflictError(f"{actor} has already decided request {code}")
    behalf = (on_behalf_of or "").strip()
    if behalf:
        verdict = can_act_for(
            db,
            actor,
            behalf,
            str(request["kind"]),
            int(request["amount_cents"]),
            decided_day.isoformat(),
        )
        if not verdict["allowed"]:
            raise StateError(f"{actor} holds no delegation to act for {behalf}")
    required_role = str(request["required_role"] or "")
    if required_role:
        # A delegate inherits the delegator's role for this check: the
        # authority being exercised is the delegator's, not their own.
        role = actor_role(db, behalf or actor, {})
        if role != required_role:
            raise StateError(
                f"request {code} needs a {required_role} approver;"
                f" {behalf or actor} does not hold that role"
            )
    # SoD is checked against the entity, not the request: the person
    # who created the order / assessed the credit must not also be
    # the one whose decision applies it.
    sod.require_sod_clear(
        db, actor, str(request["kind"]), str(request["entity_code"]), "approval.decide"
    )
    if decision == "approve":
        # The applying act has its own SoD pair (create vs approve,
        # assess vs apply); check it now so quorum cannot launder a
        # conflict the direct command would have refused.
        applying = {
            "purchase": "purchase_order.approve",
            "credit": "credit.apply_limit",
            "contract": "contract.renewal_decide",
        }.get(str(request["kind"]))
        if applying:
            sod.require_sod_clear(
                db, actor, str(request["kind"]), str(request["entity_code"]), applying
            )
    db.execute(
        "INSERT INTO approval_decisions (request_id, approver, decision, note,"
        " on_behalf_of, decided_at) VALUES (?, ?, ?, ?, ?, ?)",
        (request["id"], actor, decision, v.optional_text(note, "note"), behalf, moment_text),
    )
    db.audit(
        actor,
        "approval.decide",
        "approval_request",
        int(request["id"]),
        {"code": code, "decision": decision, "entity": request["entity_code"]},
    )
    updated = get_request(db, code)
    if decision == "reject":
        db.execute(
            "UPDATE approval_requests SET status = 'rejected', decided_at = ? WHERE id = ?",
            (moment_text, request["id"]),
        )
        return get_request(db, code)
    if int(updated["approvals"]) >= int(request["required_approvals"]):
        applied, detail = _apply_outcome(db, actor, request)
        db.execute(
            "UPDATE approval_requests SET status = 'approved', decided_at = ?,"
            " applied = ?, apply_detail = ? WHERE id = ?",
            (moment_text, 1 if applied else 0, detail, request["id"]),
        )
        db.audit(
            actor,
            "approval.approved",
            "approval_request",
            int(request["id"]),
            {"code": code, "applied": applied, "detail": detail},
        )
    return get_request(db, code)


@mutation
def withdraw(db: Database, actor: str, code: str, reason: str = "") -> Row:
    request = get_request(db, code)
    if request["status"] != "pending":
        raise StateError(f"approval request {code} is already {request['status']}")
    if actor != request["requested_by"]:
        raise StateError("only the requester can withdraw an approval request")
    db.execute(
        "UPDATE approval_requests SET status = 'withdrawn', decided_at = ?,"
        " apply_detail = ? WHERE id = ?",
        (utc_now(), v.optional_text(reason, "reason"), request["id"]),
    )
    db.audit(actor, "approval.withdraw", "approval_request", int(request["id"]), {"code": code})
    return get_request(db, code)


@mutation
def expire_overdue(db: Database, actor: str, as_of: str) -> dict[str, Any]:
    """Sweep pending requests past their expiry date to ``expired``."""
    day = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT id, code FROM approval_requests WHERE status = 'pending'"
        " AND expires_on IS NOT NULL AND expires_on < ? ORDER BY code",
        (day.isoformat(),),
    )
    for row in rows:
        db.execute("UPDATE approval_requests SET status = 'expired' WHERE id = ?", (row["id"],))
        db.audit(
            actor, "approval.expire", "approval_request", int(row["id"]), {"code": row["code"]}
        )
    return {"as_of": day.isoformat(), "expired": [str(row["code"]) for row in rows]}
