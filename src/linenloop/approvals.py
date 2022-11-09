"""Approval requests: quorum decisions that apply real outcomes.

A request names a kind and entity (a purchase order, a credit
assessment, a contract renewal, or a general matter), an amount, and
the quorum the matching policy demands. Decisions accumulate until
quorum approves or any single rejection vetoes -- a rejection is a
person saying "no", and outvoting it would make the record lie.

When quorum approves, the outcome is applied through the existing
domain function, never by editing the entity table here:

* ``purchase`` calls ``approve_purchase_order`` (which itself refuses
  the order's creator, so the second-person rule survives quorum);
* ``credit`` calls ``apply_recommended_limit`` (assessor cannot apply);
* ``contract`` records only: ``decide_renewal`` needs the successor
  contract code, which a request does not carry, so applying it here
  would invent data. The renewal is decided through its own command
  with this approval as the recorded authority;
* ``general`` records only.

If applying fails (the order was cancelled meanwhile, the decider
created it), the approval still stands as a decision and the failure
is recorded in ``apply_detail`` -- losing the decision because the
world moved would be worse than reporting it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from linenloop import sod
from linenloop import validation as v
from linenloop.approval_policy import (
    APPROVAL_KINDS,
    DEFAULT_REQUIRED_APPROVALS,
    DEFAULT_SLA_HOURS,
    resolve_policy,
)
from linenloop.credit import apply_recommended_limit
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.delegation import can_act_for
from linenloop.errors import ConflictError, LinenloopError, NotFoundError, StateError
from linenloop.purchase_orders import approve_purchase_order, get_purchase_order
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.workflow_instances import actor_role

REQUEST_STATUSES = ("pending", "approved", "rejected", "withdrawn", "expired")
DECISIONS = ("approve", "reject")
_ENTITY_TABLES = {
    "purchase": "purchase_orders",
    "credit": "credit_assessments",
    "contract": "contract_renewals",
}


def _entity_amount(db: Database, kind: str, entity_code: str) -> int:
    """Default amount from the entity itself when the caller omits it."""
    if kind == "purchase":
        return int(get_purchase_order(db, entity_code)["total_cents"])
    if kind == "credit":
        row = db.query_one(
            "SELECT recommended_limit_cents FROM credit_assessments WHERE code = ?",
            (entity_code,),
        )
        return int(row["recommended_limit_cents"]) if row else 0
    return 0


def _require_entity(db: Database, kind: str, entity_code: str) -> None:
    table = _ENTITY_TABLES.get(kind)
    if table is None:
        return
    # Table names come from the closed mapping above, never from input.
    row = db.query_one(f"SELECT id FROM {table} WHERE code = ?", (entity_code,))  # noqa: S608
    if row is None:
        raise NotFoundError(f"no such {kind} entity: {entity_code}")


def get_request(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db, "SELECT * FROM approval_requests WHERE code = ?", code, "approval request"
    )
    counts = db.query(
        "SELECT decision, COUNT(*) AS n FROM approval_decisions"
        " WHERE request_id = ? GROUP BY decision",
        (row["id"],),
    )
    tally = {str(item["decision"]): int(item["n"]) for item in counts}
    return {
        **row,
        "approvals": tally.get("approve", 0),
        "rejections": tally.get("reject", 0),
        "decisions": db.query(
            "SELECT approver, decision, note, on_behalf_of, decided_at"
            " FROM approval_decisions WHERE request_id = ? ORDER BY id",
            (row["id"],),
        ),
    }


def list_requests(
    db: Database,
    status: str | None = None,
    kind: str | None = None,
    requested_by: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if kind is not None:
        kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    status = v.check_listing(limit, status, REQUEST_STATUSES)
    return db.query(
        "SELECT r.*, (SELECT COUNT(*) FROM approval_decisions d"
        "  WHERE d.request_id = r.id AND d.decision = 'approve') AS approvals"
        " FROM approval_requests r"
        " WHERE (? IS NULL OR r.status = ?) AND (? IS NULL OR r.kind = ?)"
        " AND (? IS NULL OR r.requested_by = ?)"
        " ORDER BY r.requested_at, r.code LIMIT ?",
        (status, status, kind, kind, requested_by, requested_by, limit),
    )


@mutation
def request_approval(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    entity_code: str,
    amount_cents: int | None = None,
    reason: str = "",
    required_approvals: int | None = None,
    expires_on: str | None = None,
    instance_code: str = "",
    requested_at: str | None = None,
) -> Row:
    code = v.require_code(code, "request code")
    kind = v.require_choice(kind, APPROVAL_KINDS, "approval kind")
    entity_code = v.require_code(entity_code, "entity code")
    _require_entity(db, kind, entity_code)
    if instance_code:
        instance_code = v.require_code(instance_code, "instance code")
        found = db.query_one("SELECT id FROM workflow_instances WHERE code = ?", (instance_code,))
        if found is None:
            raise NotFoundError(f"no such workflow instance: {instance_code}")
    amount = _entity_amount(db, kind, entity_code) if amount_cents is None else amount_cents
    v.require_int(amount, "amount", 0)
    expires = v.parse_date(expires_on, "expiry date") if expires_on else None
    requested = v.parse_moment(requested_at, "requested at") if requested_at else None
    requested_text = requested.isoformat(timespec="seconds") if requested else utc_now()
    if expires and expires < date.fromisoformat(requested_text[:10]):
        raise ConflictError("approval expiry must not be before the request date")
    ensure_new_code(db, "approval_requests", code, "approval request")
    pending = db.query_one(
        "SELECT code FROM approval_requests WHERE kind = ? AND entity_code = ?"
        " AND status = 'pending'",
        (kind, entity_code),
    )
    if pending:
        raise ConflictError(f"{kind} {entity_code} already has pending request {pending['code']}")
    policy = resolve_policy(db, kind, amount)
    if required_approvals is not None:
        v.require_int(required_approvals, "required approvals", 1, 10)
        quorum = required_approvals
    elif policy is not None:
        quorum = int(policy["required_approvals"])
    else:
        quorum = DEFAULT_REQUIRED_APPROVALS
    cursor = db.execute(
        "INSERT INTO approval_requests (code, kind, entity_code, requested_by, amount_cents,"
        " reason, status, required_approvals, required_role, sla_hours, policy_code,"
        " instance_code, requested_at, expires_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            kind,
            entity_code,
            actor,
            amount,
            v.optional_text(reason, "reason"),
            quorum,
            str(policy["required_role"]) if policy else "",
            int(policy["sla_hours"]) if policy else DEFAULT_SLA_HOURS,
            str(policy["code"]) if policy else "",
            instance_code,
            requested_text,
            expires.isoformat() if expires else None,
            utc_now(),
        ),
    )
    request_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "approval.request",
        "approval_request",
        request_id,
        {"code": code, "kind": kind, "entity": entity_code, "amount_cents": amount},
    )
    return get_request(db, code)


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
