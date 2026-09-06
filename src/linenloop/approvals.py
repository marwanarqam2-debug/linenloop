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

from linenloop import validation as v
from linenloop.approval_policy import (
    APPROVAL_KINDS,
    DEFAULT_REQUIRED_APPROVALS,
    DEFAULT_SLA_HOURS,
    resolve_policy,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.purchase_orders import get_purchase_order
from linenloop.records import ensure_new_code, fetch_by_code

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
