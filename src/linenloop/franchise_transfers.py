"""Transfer/assignment of a franchise to a new franchisee.

The agreement (term, grants, assignments, statement history) stays
whole; only the franchisee changes, on completion. The franchisor's
transfer fee is the agreement's contracted rate on the stated price,
computed exactly at proposal. Approval is a workflow with guards --
incoming franchisee active, no arrears at the effective date, no
open critical findings, no competing live transfer -- and rejection
needs a reason. Completion before the effective date is refused.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.arithmetic import bps_amount
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.franchise_agreements import arrears_count, get_agreement
from linenloop.franchise_common import parse_on, require_cents
from linenloop.franchisees import require_franchisee
from linenloop.records import ensure_new_code, fetch_by_code, list_select

TRANSFER_STATUSES = ("draft", "submitted", "approved", "rejected", "completed", "cancelled")
_SELECT = (
    "SELECT tr.*, a.code AS agreement_code, ff.code AS from_franchisee_code, "
    "tf.code AS to_franchisee_code FROM franchise_transfers tr "
    "JOIN franchise_agreements a ON a.id = tr.agreement_id "
    "JOIN franchisees ff ON ff.id = tr.from_franchisee_id "
    "JOIN franchisees tf ON tf.id = tr.to_franchisee_id"
)


@mutation
def add_transfer(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    to_franchisee_code: str,
    proposed_on: str,
    effective_on: str,
    price_cents: int,
) -> Row:
    code = v.require_code(code, "transfer code")
    proposed = parse_on(proposed_on, "proposed date")
    effective = parse_on(effective_on, "effective date")
    price = require_cents(price_cents, "transfer price", minimum=0)
    agreement = get_agreement(db, agreement_code)
    if agreement["status"] != "active":
        raise StateError(
            f"agreement {agreement_code} is {agreement['status']}; only active agreements transfer"
        )
    incoming = require_franchisee(db, to_franchisee_code, "prospect", "active")
    if int(incoming["id"]) == int(agreement["franchisee_id"]):
        raise ValidationError("transfer target is already the franchisee")
    if effective <= proposed:
        raise ValidationError("effective date must be after the proposed date")
    if not str(agreement["starts_on"]) <= effective.isoformat() <= str(agreement["ends_on"]):
        raise ValidationError(f"effective date {effective_on} is outside the agreement term")
    fee = bps_amount(price, int(agreement["transfer_fee_bps"]))
    ensure_new_code(db, "franchise_transfers", code, "franchise transfer")
    cursor = db.execute(
        "INSERT INTO franchise_transfers (code, agreement_id, from_franchisee_id,"
        " to_franchisee_id, proposed_on, effective_on, price_cents, transfer_fee_bps,"
        " fee_cents, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            agreement["franchisee_id"],
            incoming["id"],
            proposed.isoformat(),
            effective.isoformat(),
            price,
            agreement["transfer_fee_bps"],
            fee,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "franchise_transfer.add",
        "franchise_transfer",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "agreement": agreement_code,
            "to": to_franchisee_code,
            "price_cents": price,
            "fee_cents": fee,
        },
    )
    return get_transfer(db, code)


def get_transfer(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _SELECT + " WHERE tr.code = ?", code, "franchise transfer", "transfer code"
    )


def list_transfers(
    db: Database, status: str | None = None, agreement_code: str | None = None, limit: int = 500
) -> list[Row]:
    checked = v.check_listing(limit, status, TRANSFER_STATUSES)
    return list_select(
        db,
        _SELECT,
        "tr.proposed_on, tr.code",
        limit,
        ("tr.status", checked),
        ("a.code", agreement_code),
    )


@mutation
def set_transfer_status(db: Database, actor: str, code: str, status: str, reason: str = "") -> Row:
    """Submit a draft, or cancel a live transfer with a reason."""
    status = v.require_choice(status, ("submitted", "cancelled"), "status")
    row = get_transfer(db, code)
    allowed = {
        "draft": ("submitted", "cancelled"),
        "submitted": ("cancelled",),
        "approved": ("cancelled",),
    }
    if status not in allowed.get(str(row["status"]), ()):
        raise StateError(f"transfer {code} cannot move from {row['status']} to {status}")
    if status == "cancelled":
        reason = v.require_text(reason, "cancel reason")
        db.execute(
            "UPDATE franchise_transfers SET status = 'cancelled', decision_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
    else:
        competing = db.query_one(
            "SELECT code FROM franchise_transfers WHERE agreement_id = ? AND id != ? "
            "AND status IN ('submitted', 'approved')",
            (row["agreement_id"], row["id"]),
        )
        if competing:
            raise ConflictError(f"agreement already has live transfer {competing['code']}")
        db.execute("UPDATE franchise_transfers SET status = 'submitted' WHERE id = ?", (row["id"],))
    db.audit(
        actor,
        f"franchise_transfer.{status}",
        "franchise_transfer",
        int(row["id"]),
        {"code": code, "from": row["status"], "to": status},
    )
    return get_transfer(db, code)


@mutation
def decide_transfer(
    db: Database, actor: str, code: str, decision: str, on: str, reason: str = ""
) -> Row:
    """Approve (guards checked) or reject (reason required) a submission."""
    decision = v.require_choice(decision, ("approved", "rejected"), "decision")
    day = parse_on(on, "decision date")
    row = get_transfer(db, code)
    if row["status"] != "submitted":
        raise StateError(
            f"transfer {code} is {row['status']}; only submitted transfers are decided"
        )
    if day < date.fromisoformat(str(row["proposed_on"])):
        raise ValidationError(f"decision date {on} precedes the proposal")
    if decision == "rejected":
        reason = v.require_text(reason, "rejection reason")
    else:
        require_franchisee(db, str(row["to_franchisee_code"]), "active")
        effective = date.fromisoformat(str(row["effective_on"]))
        if arrears_count(db, int(row["agreement_id"]), effective):
            raise ConflictError(
                "agreement has arrears at the effective date; clear them before transfer"
            )
        critical = db.query_one(
            "SELECT COUNT(*) AS n FROM franchise_audit_findings fi "
            "JOIN franchise_audits au ON au.id = fi.audit_id "
            "WHERE au.agreement_id = ? AND fi.status = 'open' "
            "AND fi.severity = 'critical'",
            (row["agreement_id"],),
        )
        if critical and int(critical["n"]) > 0:
            raise ConflictError("agreement has open critical findings; cure them before transfer")
    db.execute(
        "UPDATE franchise_transfers SET status = ?, decided_by = ?, "
        "decided_on = ?, decision_reason = ? WHERE id = ?",
        (decision, actor, day.isoformat(), reason, row["id"]),
    )
    db.audit(
        actor,
        f"franchise_transfer.{decision}",
        "franchise_transfer",
        int(row["id"]),
        {"code": code, "decided_on": day.isoformat(), "reason": reason},
    )
    return get_transfer(db, code)


@mutation
def complete_transfer(db: Database, actor: str, code: str, on: str) -> Row:
    """Complete on/after the effective date: the agreement changes hands.

    Grants, assignments and statements belong to the agreement and
    move with it; the outgoing franchisee's status is untouched
    (exit is its own explicit decision).
    """
    day = parse_on(on, "completion date")
    row = get_transfer(db, code)
    if row["status"] != "approved":
        raise StateError(f"transfer {code} is {row['status']}; only approved transfers complete")
    if day < date.fromisoformat(str(row["effective_on"])):
        raise ValidationError(f"completion {on} precedes the effective date {row['effective_on']}")
    agreement = get_agreement(db, str(row["agreement_code"]))
    if agreement["status"] != "active":
        raise StateError(
            f"agreement {row['agreement_code']} is {agreement['status']}; it no longer transfers"
        )
    if int(agreement["franchisee_id"]) != int(row["from_franchisee_id"]):
        raise ConflictError("agreement has already changed hands since approval")
    db.execute(
        "UPDATE franchise_agreements SET franchisee_id = ? WHERE id = ?",
        (row["to_franchisee_id"], row["agreement_id"]),
    )
    db.execute(
        "UPDATE franchise_transfers SET status = 'completed', completed_on = ? WHERE id = ?",
        (day.isoformat(), row["id"]),
    )
    db.audit(
        actor,
        "franchise_transfer.complete",
        "franchise_transfer",
        int(row["id"]),
        {
            "code": code,
            "agreement": row["agreement_code"],
            "from": row["from_franchisee_code"],
            "to": row["to_franchisee_code"],
            "fee_cents": row["fee_cents"],
        },
    )
    return get_transfer(db, code)
