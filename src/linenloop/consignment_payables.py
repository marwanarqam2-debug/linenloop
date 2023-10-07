"""Consignment payables: consumption billed, settled and aged."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.consignment import get_agreement
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import fetch_by_code

PAYABLE_STATUSES = ("open", "settled")


def list_movements(db: Database, code: str, limit: int = 200) -> list[Row]:
    agreement = get_agreement(db, code)
    return db.query(
        "SELECT * FROM consignment_movements WHERE agreement_id = ? ORDER BY id DESC LIMIT ?",
        (agreement["id"], v.require_int(limit, "limit", 1, 10000)),
    )


def list_payables(
    db: Database,
    status: str | None = None,
    supplier_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PAYABLE_STATUSES)
    return db.query(
        "SELECT pay.*, ca.code AS agreement_code, s.code AS supplier_code,"
        " c.code AS consumable_code FROM consignment_payables pay"
        " JOIN consignment_agreements ca ON ca.id = pay.agreement_id"
        " JOIN suppliers s ON s.id = ca.supplier_id"
        " JOIN consumables c ON c.id = ca.consumable_id"
        " WHERE (? IS NULL OR pay.status = ?) AND (? IS NULL OR s.code = ?)"
        " ORDER BY pay.due_on, pay.code LIMIT ?",
        (status, status, supplier_code, supplier_code, limit),
    )


@mutation
def settle_payable(
    db: Database,
    actor: str,
    payable_code: str,
    settled_on: str,
    settlement_ref: str,
) -> Row:
    payable = fetch_by_code(
        db,
        "SELECT * FROM consignment_payables WHERE code = ?",
        payable_code,
        "consignment payable",
        "payable code",
    )
    if payable["status"] != "open":
        raise StateError(f"payable {payable_code} is {payable['status']}; it cannot settle")
    db.execute(
        "UPDATE consignment_payables SET status = 'settled', settled_on = ?,"
        " settlement_ref = ? WHERE id = ?",
        (
            v.parse_date(settled_on, "settled date").isoformat(),
            v.require_text(settlement_ref, "settlement reference", 100),
            payable["id"],
        ),
    )
    db.audit(
        actor,
        "consignment.settle",
        "consignment_payable",
        int(payable["id"]),
        {"code": payable_code, "amount_cents": payable["amount_cents"]},
    )
    return fetch_by_code(
        db,
        "SELECT * FROM consignment_payables WHERE code = ?",
        payable_code,
        "consignment payable",
        "payable code",
    )


def overdue_payables(db: Database, as_of: str) -> list[Row]:
    on = v.parse_date(as_of, "as-of date")
    rows = [row for row in list_payables(db, "open") if str(row["due_on"]) < on.isoformat()]
    return [{**row, "days_overdue": (on - v.parse_date(str(row["due_on"]))).days} for row in rows]


def consignment_position(db: Database) -> list[Row]:
    """Held (not owned) value and open payables per supplier."""
    return db.query(
        "SELECT s.code AS supplier_code, COUNT(DISTINCT ca.id) AS agreements,"
        " COALESCE(SUM(ca.held_quantity * ca.unit_price_millicents) / 1000, 0)"
        "   AS held_value_cents,"
        " COALESCE((SELECT SUM(pay.amount_cents) FROM consignment_payables pay"
        "   JOIN consignment_agreements a2 ON a2.id = pay.agreement_id"
        "   WHERE a2.supplier_id = s.id AND pay.status = 'open'), 0)"
        "   AS open_payable_cents"
        " FROM consignment_agreements ca JOIN suppliers s ON s.id = ca.supplier_id"
        " WHERE ca.status IN ('active', 'suspended') GROUP BY s.id ORDER BY s.code"
    )
