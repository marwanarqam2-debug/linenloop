"""Pack recalls: finding and accounting for suspect sterile packs.

A recall is scoped by cycle, pack type, holder and/or sterilisation
window -- at least one scope. Initiating snapshots matching packs
with their value in cents and moves them to ``recalled``; opened
packs stay opened but still need a confirmed-used disposition."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, ValidationError
from linenloop.healthcare_common import (
    SEVERITIES,
    checked_moment,
    insert_row,
    set_pack_status,
)
from linenloop.pack_types import get_pack_type
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.sterilisation import get_cycle

RECALL_STATUSES = ("open", "contained", "closed")
DISPOSITIONS = (
    "returned",
    "destroyed",
    "reprocessed",
    "confirmed_used",
    "not_found",
    "waived",
)
_SELECT = (
    "SELECT r.*, cy.code AS cycle_code, t.code AS pack_type_code,"
    " cu.code AS customer_code,"
    " (SELECT COUNT(*) FROM recall_lines l WHERE l.recall_id = r.id) AS line_count,"
    " (SELECT COUNT(*) FROM recall_lines l WHERE l.recall_id = r.id"
    "   AND l.disposition IN ('pending', 'not_found')) AS undecided_lines,"
    " (SELECT COALESCE(SUM(l.pack_value_cents), 0) FROM recall_lines l"
    "   WHERE l.recall_id = r.id"
    "   AND l.disposition IN ('pending', 'not_found')) AS value_at_risk_cents"
    " FROM pack_recalls r"
    " LEFT JOIN sterilisation_cycles cy ON cy.id = r.cycle_id"
    " LEFT JOIN sterile_pack_types t ON t.id = r.pack_type_id"
    " LEFT JOIN customers cu ON cu.id = r.customer_id"
)


def _matching_packs(
    db: Database,
    cycle_id: int | None,
    pack_type_id: int | None,
    customer_id: int | None,
    sterilised_from: str | None,
    sterilised_to: str | None,
) -> list[Row]:
    return db.query(
        "SELECT p.*, t.price_cents FROM sterile_packs p"
        " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " WHERE p.sterilised_at IS NOT NULL"
        " AND p.status IN ('sterile', 'issued', 'reserved', 'opened',"
        "   'returned_soiled', 'quarantined', 'expired')"
        " AND (? IS NULL OR p.last_cycle_id = ?)"
        " AND (? IS NULL OR p.pack_type_id = ?)"
        " AND (? IS NULL OR p.holder_customer_id = ?)"
        " AND (? IS NULL OR substr(p.sterilised_at, 1, 10) >= ?)"
        " AND (? IS NULL OR substr(p.sterilised_at, 1, 10) <= ?)"
        " ORDER BY p.code",
        (
            cycle_id,
            cycle_id,
            pack_type_id,
            pack_type_id,
            customer_id,
            customer_id,
            sterilised_from,
            sterilised_from,
            sterilised_to,
            sterilised_to,
        ),
    )


@mutation
def initiate_recall(
    db: Database,
    actor: str,
    code: str,
    reason: str,
    severity: str,
    initiated_at: str,
    cycle_code: str | None = None,
    pack_type_code: str | None = None,
    customer_code: str | None = None,
    sterilised_from: str | None = None,
    sterilised_to: str | None = None,
) -> Row:
    """Open a recall over a declared scope; empty scopes are refused."""
    code = v.require_code(code, "recall code")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    if not any((cycle_code, pack_type_code, customer_code, sterilised_from, sterilised_to)):
        raise ValidationError("a recall needs a scope: cycle, pack type, customer or window")
    cycle_id = int(get_cycle(db, cycle_code)["id"]) if cycle_code else None
    pack_type_id = int(get_pack_type(db, pack_type_code)["id"]) if pack_type_code else None
    customer_id = int(get_customer(db, customer_code)["id"]) if customer_code else None
    from_on = (
        v.parse_date(sterilised_from, "sterilised from").isoformat() if sterilised_from else None
    )
    to_on = v.parse_date(sterilised_to, "sterilised to").isoformat() if sterilised_to else None
    if from_on and to_on and to_on < from_on:
        raise ValidationError("sterilised to must not be before sterilised from")
    packs = _matching_packs(db, cycle_id, pack_type_id, customer_id, from_on, to_on)
    if not packs:
        raise ConflictError("no sterilised packs match the recall scope")
    ensure_new_code(db, "pack_recalls", code, "pack recall")
    recall_id = insert_row(
        db,
        "pack_recalls",
        {
            "code": code,
            "reason": v.require_text(reason, "reason", 1000),
            "severity": severity,
            "cycle_id": cycle_id,
            "pack_type_id": pack_type_id,
            "customer_id": customer_id,
            "sterilised_from": from_on,
            "sterilised_to": to_on,
            "initiated_by": actor,
            "initiated_at": checked_moment(initiated_at, "initiated at"),
            "created_at": utc_now(),
        },
    )
    for pack in packs:
        insert_row(
            db,
            "recall_lines",
            {
                "recall_id": recall_id,
                "pack_id": int(pack["id"]),
                "pack_value_cents": int(pack["price_cents"]),
            },
        )
        if pack["status"] != "opened":
            set_pack_status(
                db, actor, pack, "recall", "recalled", initiated_at, detail=reason, reference=code
            )
    db.audit(
        actor,
        "recall.initiate",
        "pack_recall",
        recall_id,
        {"code": code, "packs": len(packs), "severity": severity},
    )
    return get_recall(db, code)


def get_recall(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE r.code = ?", code, "pack recall", "recall code")


def list_recalls(
    db: Database,
    status: str | None = None,
    severity: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RECALL_STATUSES)
    severity = v.require_choice(severity, SEVERITIES, "severity") if severity else None
    return list_select(
        db,
        _SELECT,
        "r.initiated_at DESC, r.code",
        limit,
        ("r.status", status),
        ("r.severity", severity),
    )


def list_recall_lines(db: Database, recall_code: str) -> list[Row]:
    recall = get_recall(db, recall_code)
    return db.query(
        "SELECT l.*, p.code AS pack_code, p.status AS pack_status,"
        " t.code AS pack_type_code, cu.code AS holder_customer_code"
        " FROM recall_lines l JOIN sterile_packs p ON p.id = l.pack_id"
        " JOIN sterile_pack_types t ON t.id = p.pack_type_id"
        " LEFT JOIN customers cu ON cu.id = p.holder_customer_id"
        " WHERE l.recall_id = ? ORDER BY p.code",
        (recall["id"],),
    )
