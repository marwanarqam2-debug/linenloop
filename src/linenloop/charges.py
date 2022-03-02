"""Loss and damage charges: turning delivery variance into money, fairly.

When a collection brings back fewer pieces than planned, the shortfall is
either still at the customer or lost. Charges are generated explicitly
from a delivered delivery's variance — never as a silent side effect of
completing it — with a tolerance so small counting differences do not
become invoices. Damaged pieces recorded at collection generate damage
charges at an explicit unit price, because a repairable tear is not a
full replacement.

A charge is pending until an invoice picks it up, or staff waive or
dispute it. Generation is idempotent per delivery, item and kind:
re-running updates a pending charge (for example with a different
tolerance) and leaves invoiced, waived or disputed charges untouched,
reporting them as skipped rather than rewriting settled decisions.
"""

from __future__ import annotations

from typing import Any

from linenloop.customers import get_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.deliveries import get_delivery, list_delivery_lines
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)

CHARGE_KINDS = ("loss", "damage")
CHARGE_STATUSES = ("pending", "invoiced", "waived", "disputed")


def _insert_charge(
    db: Database,
    actor: str,
    code: str,
    customer_id: int,
    delivery_id: int | None,
    item_id: int,
    kind: str,
    quantity: int,
    unit_cents: int,
    reason: str,
    incurred_on: str,
) -> int:
    cursor = db.execute(
        "INSERT INTO charges (code, customer_id, delivery_id, item_id, kind, quantity,"
        " unit_cents, amount_cents, reason, incurred_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer_id,
            delivery_id,
            item_id,
            kind,
            quantity,
            unit_cents,
            quantity * unit_cents,
            reason,
            incurred_on,
            utc_now(),
        ),
    )
    charge_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "charge.add",
        "charge",
        charge_id,
        {"code": code, "kind": kind, "quantity": quantity, "amount_cents": quantity * unit_cents},
    )
    return charge_id


def add_charge(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    item_code: str,
    kind: str,
    quantity: int,
    incurred_on: str,
    unit_cents: int | None = None,
    reason: str = "",
) -> Row:
    """Record a manual charge, e.g. loss found at a stocktake."""
    actor = require_actor(actor)
    code = require_code(code, "charge code")
    kind = require_choice(kind, CHARGE_KINDS, "charge kind")
    require_int(quantity, "quantity", 1, 1000000)
    day = parse_date(incurred_on, "incurred date")
    with db.write():
        customer = get_customer(db, customer_code)
        item = get_item(db, item_code)
        if unit_cents is None:
            if kind == "damage":
                raise ValidationError(
                    "damage charges need an explicit unit price; a repairable"
                    " piece is not automatically a full replacement"
                )
            unit_cents = int(item["replacement_cents"])
        require_int(unit_cents, "unit price", minimum=0)
        if db.query_one("SELECT id FROM charges WHERE code = ?", (code,)):
            raise ConflictError(f"charge code already exists: {code}")
        _insert_charge(
            db,
            actor,
            code,
            int(customer["id"]),
            None,
            int(item["id"]),
            kind,
            quantity,
            unit_cents,
            optional_text(reason, "reason"),
            day.isoformat(),
        )
    return get_charge(db, code)


def get_charge(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT ch.*, cu.code AS customer_code, i.code AS item_code,"
        " d.code AS delivery_code, inv.code AS invoice_code FROM charges ch"
        " JOIN customers cu ON cu.id = ch.customer_id"
        " JOIN items i ON i.id = ch.item_id"
        " LEFT JOIN deliveries d ON d.id = ch.delivery_id"
        " LEFT JOIN invoices inv ON inv.id = ch.invoice_id WHERE ch.code = ?",
        (code,),
    )
    if row is None:
        raise NotFoundError(f"no such charge: {code}")
    return row


def list_charges(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, CHARGE_STATUSES, "status")
    return db.query(
        "SELECT ch.*, cu.code AS customer_code, i.code AS item_code,"
        " d.code AS delivery_code FROM charges ch"
        " JOIN customers cu ON cu.id = ch.customer_id"
        " JOIN items i ON i.id = ch.item_id"
        " LEFT JOIN deliveries d ON d.id = ch.delivery_id"
        " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR ch.status = ?)"
        " ORDER BY ch.incurred_on, ch.code LIMIT ?",
        (customer_code, customer_code, status, status, limit),
    )


def generate_charges(
    db: Database,
    actor: str,
    delivery_code: str,
    tolerance: int = 0,
    damage_unit_cents: int | None = None,
) -> dict[str, Any]:
    """Create or refresh pending charges from one delivery's variance.

    Loss: collected shortfall beyond ``tolerance``, at replacement price.
    Damage: pieces recorded damaged at collection, at ``damage_unit_cents``
    (required when any damaged pieces exist, for the reason in
    :func:`add_charge`).
    """
    actor = require_actor(actor)
    require_int(tolerance, "tolerance", 0, 1000000)
    created: list[Row] = []
    updated: list[Row] = []
    skipped: list[Row] = []
    with db.write():
        delivery = get_delivery(db, delivery_code)
        if delivery["status"] != "delivered":
            raise StateError(
                f"delivery {delivery_code} is {delivery['status']}; charges need actuals"
            )
        customer = get_customer(db, str(delivery["customer_code"]))
        for line in list_delivery_lines(db, delivery_code):
            if line["kind"] != "collect":
                continue
            item = get_item(db, str(line["item_code"]))
            planned = int(line["quantity_planned"])
            actual = int(line["quantity_actual"] or 0)
            damaged = int(line["quantity_damaged"] or 0)
            candidates = [
                ("loss", max(0, planned - actual - tolerance), int(item["replacement_cents"])),
                ("damage", damaged, damage_unit_cents),
            ]
            for kind, quantity, unit_cents in candidates:
                if kind == "damage" and quantity > 0 and unit_cents is None:
                    raise ValidationError(
                        f"{line['item_code']} has {quantity} damaged piece(s);"
                        " pass a damage unit price to charge for them"
                    )
                existing = db.query_one(
                    "SELECT * FROM charges WHERE delivery_id = ? AND item_id = ? AND kind = ?",
                    (delivery["id"], item["id"], kind),
                )
                if existing is not None and existing["status"] != "pending":
                    skipped.append(get_charge(db, str(existing["code"])))
                    continue
                if quantity == 0:
                    if existing is not None:
                        db.execute("DELETE FROM charges WHERE id = ?", (existing["id"],))
                        db.audit(
                            actor,
                            "charge.remove",
                            "charge",
                            int(existing["id"]),
                            {"code": existing["code"], "reason": "variance within tolerance"},
                        )
                    continue
                if unit_cents is None:  # damage checked above; loss is always priced
                    raise ValidationError(f"no unit price for {kind} charge")
                if existing is None:
                    code = f"{delivery_code}-{line['item_code']}-{kind.upper()}"
                    _insert_charge(
                        db,
                        actor,
                        code,
                        int(customer["id"]),
                        int(delivery["id"]),
                        int(item["id"]),
                        kind,
                        quantity,
                        unit_cents,
                        f"generated from delivery {delivery_code} variance",
                        str(delivery["scheduled_on"]),
                    )
                    created.append(get_charge(db, code))
                else:
                    db.execute(
                        "UPDATE charges SET quantity = ?, unit_cents = ?, amount_cents = ?"
                        " WHERE id = ?",
                        (quantity, unit_cents, quantity * unit_cents, existing["id"]),
                    )
                    db.audit(
                        actor,
                        "charge.update",
                        "charge",
                        int(existing["id"]),
                        {"code": existing["code"], "quantity": quantity},
                    )
                    updated.append(get_charge(db, str(existing["code"])))
    return {"created": created, "updated": updated, "skipped": skipped}


def _set_charge_status(
    db: Database, actor: str, code: str, status: str, allowed: tuple[str, ...], reason: str
) -> Row:
    actor = require_actor(actor)
    with db.write():
        charge = get_charge(db, code)
        if charge["status"] not in allowed:
            raise StateError(f"charge {code} is {charge['status']}; it cannot become {status}")
        db.execute(
            "UPDATE charges SET status = ?, reason = ? WHERE id = ?",
            (status, optional_text(reason, "reason") or charge["reason"], charge["id"]),
        )
        db.audit(
            actor,
            f"charge.{status}",
            "charge",
            int(charge["id"]),
            {"from": charge["status"], "reason": reason},
        )
    return get_charge(db, code)


def waive_charge(db: Database, actor: str, code: str, reason: str) -> Row:
    """Write a charge off, with the reason on record. Waiving is final."""
    return _set_charge_status(
        db, actor, code, "waived", ("pending", "disputed"), require_text(reason, "reason")
    )


def dispute_charge(db: Database, actor: str, code: str, reason: str = "") -> Row:
    """Park a charge while the customer queries it; invoices skip it."""
    return _set_charge_status(db, actor, code, "disputed", ("pending",), reason)


def reinstate_charge(db: Database, actor: str, code: str) -> Row:
    """Return a disputed charge to pending once the query is resolved."""
    return _set_charge_status(db, actor, code, "pending", ("disputed",), "")
