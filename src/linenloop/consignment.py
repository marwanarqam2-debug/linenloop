"""Consignment stock: held on site, owned by the supplier until used.

Consignment inverts purchasing: receipt creates no payable and no
owned stock (it must never inflate the FIFO valuation), consumption
is the taxable event that creates a payable at the agreed per-unit
price, and a stocktake variance is either shrinkage to bill or a
surplus to hand back. Held quantity lives on the agreement and every
change writes a movement, so the two can be reconciled -- and the
doctor checks they still agree. Prices are millicents per base unit
so a chemical priced per millilitre does not round to free.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.consumables import get_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import get_supplier_product, require_active_supplier

AGREEMENT_STATUSES = ("draft", "active", "suspended", "closed")
PAYABLE_STATUSES = ("open", "settled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_SELECT = (
    "SELECT ca.*, s.code AS supplier_code, p.code AS plant_code,"
    " c.code AS consumable_code, c.unit,"
    " CAST(ca.held_quantity * ca.unit_price_millicents AS INTEGER) / 1000"
    "   AS held_value_cents,"
    " COALESCE((SELECT SUM(amount_cents) FROM consignment_payables pay"
    "   WHERE pay.agreement_id = ca.id AND pay.status = 'open'), 0)"
    "   AS open_payable_cents"
    " FROM consignment_agreements ca JOIN suppliers s ON s.id = ca.supplier_id"
    " LEFT JOIN plants p ON p.id = ca.plant_id"
    " JOIN consumables c ON c.id = ca.consumable_id"
)


def payable_for(quantity: int, unit_price_millicents: int) -> int:
    """Payable cents for a consumption, rounded to the nearest cent."""
    v.require_int(quantity, "quantity", 0, 1000000000)
    v.require_int(unit_price_millicents, "unit price millicents", 0, 1000000000)
    return round(quantity * unit_price_millicents / 1000)


@mutation
def add_agreement(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    consumable_code: str,
    unit_price_millicents: int,
    starts_on: str,
    plant_code: str | None = None,
    sku: str = "",
    max_quantity: int = 0,
    ends_on: str | None = None,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "consignment agreement code")
    supplier = require_active_supplier(db, supplier_code)
    consumable = get_consumable(db, consumable_code)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    if sku:
        product = get_supplier_product(db, supplier_code, sku)
        if int(product["consumable_id"] or 0) != int(consumable["id"]):
            raise ConflictError(f"sku {sku} does not map to consumable {consumable_code}")
    start = v.parse_date(starts_on, "start date")
    end = v.parse_date(ends_on, "end date") if ends_on else None
    if end and end < start:
        raise ConflictError("agreement end must not be before its start")
    clash = db.query_one(
        "SELECT code FROM consignment_agreements WHERE supplier_id = ?"
        " AND consumable_id = ? AND plant_id IS ? AND status IN ('draft', 'active', 'suspended')",
        (supplier["id"], consumable["id"], plant_id),
    )
    if clash:
        raise ConflictError(
            f"agreement {clash['code']} already covers {consumable_code}"
            f" from {supplier_code} at this plant"
        )
    ensure_new_code(db, "consignment_agreements", code, "consignment agreement")
    cursor = db.execute(
        "INSERT INTO consignment_agreements (code, supplier_id, plant_id, consumable_id,"
        " sku, unit_price_millicents, max_quantity, starts_on, ends_on, created_by,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            plant_id,
            consumable["id"],
            v.optional_text(sku, "sku", 64),
            v.require_int(unit_price_millicents, "unit price millicents", 0, 1000000000),
            v.require_int(max_quantity, "max quantity", 0, 1000000000),
            start.isoformat(),
            end.isoformat() if end else None,
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    agreement_id = int(cursor.lastrowid or 0)
    db.audit(actor, "consignment.add", "consignment_agreement", agreement_id, {"code": code})
    return get_agreement(db, code)


def get_agreement(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE ca.code = ?",
        code,
        "consignment agreement",
        "agreement code",
    )


def list_agreements(
    db: Database,
    status: str | None = None,
    supplier_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, AGREEMENT_STATUSES)
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR ca.status = ?) AND (? IS NULL OR s.code = ?)"
        " ORDER BY ca.code LIMIT ?",
        (status, status, supplier_code, supplier_code, limit),
    )


@mutation
def set_agreement_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, AGREEMENT_STATUSES, "status")
    agreement = get_agreement(db, code)
    check_transition(str(agreement["status"]), status, _TRANSITIONS, "consignment agreement", code)
    if status == "closed":
        if int(agreement["held_quantity"]) > 0:
            raise ConflictError(
                f"agreement {code} still holds {agreement['held_quantity']}"
                f" {agreement['unit']}; return or consume it before closing"
            )
        if int(agreement["open_payable_cents"]) > 0:
            raise ConflictError(
                f"agreement {code} has open payables of"
                f" {agreement['open_payable_cents']}c; settle them before closing"
            )
    db.execute(
        "UPDATE consignment_agreements SET status = ? WHERE id = ?",
        (status, agreement["id"]),
    )
    db.audit(
        actor,
        "consignment.status",
        "consignment_agreement",
        int(agreement["id"]),
        {"code": code, "from": agreement["status"], "to": status},
    )
    return get_agreement(db, code)


def _move(
    db: Database,
    actor: str,
    agreement: Row,
    kind: str,
    delta: int,
    occurred_on: str,
    reference: str,
    payable_cents: int = 0,
) -> int:
    held = int(agreement["held_quantity"]) + delta
    if held < 0:
        raise ConflictError(
            f"agreement {agreement['code']} holds {agreement['held_quantity']}"
            f" {agreement['unit']}; moving {-delta} would take it negative"
        )
    db.execute(
        "UPDATE consignment_agreements SET held_quantity = ? WHERE id = ?",
        (held, agreement["id"]),
    )
    cursor = db.execute(
        "INSERT INTO consignment_movements (agreement_id, kind, quantity,"
        " payable_cents, occurred_on, reference, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            agreement["id"],
            kind,
            delta,
            payable_cents,
            v.parse_date(occurred_on, "date").isoformat(),
            v.optional_text(reference, "reference", 100),
            actor,
            utc_now(),
        ),
    )
    return int(cursor.lastrowid or 0)


def _require_active(db: Database, code: str) -> Row:
    agreement = get_agreement(db, code)
    if agreement["status"] != "active":
        raise StateError(
            f"consignment agreement {code} is {agreement['status']}; stock cannot move"
        )
    return agreement


@mutation
def receive_consignment(
    db: Database,
    actor: str,
    code: str,
    quantity: int,
    received_on: str,
    reference: str = "",
) -> Row:
    """Take supplier-owned stock on site: no payable, no owned balance."""
    agreement = _require_active(db, code)
    v.require_int(quantity, "quantity", 1, 1000000000)
    maximum = int(agreement["max_quantity"])
    if maximum and int(agreement["held_quantity"]) + quantity > maximum:
        raise ConflictError(
            f"receiving {quantity} would hold"
            f" {int(agreement['held_quantity']) + quantity}, above the agreed"
            f" maximum {maximum}"
        )
    _move(db, actor, agreement, "receipt", quantity, received_on, reference)
    db.audit(
        actor,
        "consignment.receive",
        "consignment_agreement",
        int(agreement["id"]),
        {"code": code, "quantity": quantity},
    )
    return get_agreement(db, code)


@mutation
def consume_consignment(
    db: Database,
    actor: str,
    code: str,
    quantity: int,
    payable_code: str,
    consumed_on: str,
    reference: str = "",
) -> Row:
    """Use consignment stock: held falls and a payable opens at the agreed price."""
    agreement = _require_active(db, code)
    v.require_int(quantity, "quantity", 1, 1000000000)
    payable_code = v.require_code(payable_code, "payable code")
    amount = payable_for(quantity, int(agreement["unit_price_millicents"]))
    ensure_new_code(db, "consignment_payables", payable_code, "consignment payable")
    movement_id = _move(
        db, actor, agreement, "consumption", -quantity, consumed_on, reference, amount
    )
    supplier = db.query_one(
        "SELECT payment_terms_days FROM suppliers WHERE id = ?", (agreement["supplier_id"],)
    )
    terms = int(supplier["payment_terms_days"]) if supplier else 30
    due = v.parse_date(consumed_on, "consumed date") + timedelta(days=terms)
    db.execute(
        "INSERT INTO consignment_payables (code, agreement_id, movement_id, quantity,"
        " amount_cents, due_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (payable_code, agreement["id"], movement_id, quantity, amount, due.isoformat(), utc_now()),
    )
    db.audit(
        actor,
        "consignment.consume",
        "consignment_agreement",
        int(agreement["id"]),
        {"code": code, "quantity": quantity, "payable_cents": amount},
    )
    return {
        **get_agreement(db, code),
        "payable_code": payable_code,
        "payable_cents": amount,
        "due_on": due.isoformat(),
    }


@mutation
def return_consignment(
    db: Database,
    actor: str,
    code: str,
    quantity: int,
    returned_on: str,
    reference: str = "",
) -> Row:
    """Hand unused supplier stock back; no payable arises."""
    agreement = _require_active(db, code)
    v.require_int(quantity, "quantity", 1, 1000000000)
    _move(db, actor, agreement, "return", -quantity, returned_on, reference)
    db.audit(
        actor,
        "consignment.return",
        "consignment_agreement",
        int(agreement["id"]),
        {"code": code, "quantity": quantity},
    )
    return get_agreement(db, code)


@mutation
def reconcile_consignment(
    db: Database,
    actor: str,
    code: str,
    counted_quantity: int,
    counted_on: str,
    bill_shrinkage: bool = False,
    payable_code: str | None = None,
) -> Row:
    """Compare the shelf to the ledger and align held quantity to the count.

    A shortfall is shrinkage: with ``bill_shrinkage`` it is billed as
    consumption (the usual consignment term), otherwise it is written
    off as an adjustment and named in the result. A surplus aligns
    upward without a payable -- the supplier's stock is still theirs.
    """
    agreement = _require_active(db, code)
    v.require_int(counted_quantity, "counted quantity", 0, 1000000000)
    held = int(agreement["held_quantity"])
    variance = counted_quantity - held
    result: Row = {
        "agreement_code": code,
        "held_quantity": held,
        "counted_quantity": counted_quantity,
        "variance": variance,
        "billed_cents": 0,
    }
    if variance == 0:
        return result
    if variance < 0 and bill_shrinkage:
        if not payable_code:
            raise ConflictError("billing shrinkage needs a payable code")
        consumed = consume_consignment(
            db,
            actor,
            code,
            -variance,
            payable_code,
            counted_on,
            reference="stocktake shrinkage",
        )
        result["billed_cents"] = consumed["payable_cents"]
        result["payable_code"] = payable_code
    else:
        _move(db, actor, agreement, "adjustment", variance, counted_on, "stocktake")
    db.audit(
        actor,
        "consignment.reconcile",
        "consignment_agreement",
        int(agreement["id"]),
        {"code": code, "variance": variance},
    )
    return {**result, "held_quantity": get_agreement(db, code)["held_quantity"]}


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
