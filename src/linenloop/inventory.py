"""Stock pools and movements.

Stock of each item sits in exactly one pool at a time: ``plant`` (clean, on
the shelf), ``customer`` (on site, per customer), ``transit``, ``wash``,
``repair`` or ``retired``. Balances are materialised for fast reporting, but
every change also writes a movement row, so the ledger can always explain
how a balance came to be. Balances may never go negative: a movement that
would overdraw its source pool is refused inside the transaction.
"""

from __future__ import annotations

from linenloop.customers import get_customer
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, ValidationError
from linenloop.items import get_item
from linenloop.validation import optional_text, require_choice, require_int

LOCATIONS = ("plant", "customer", "transit", "wash", "repair", "retired")
# Retired is terminal for physical stock; new purchases enter at the plant
# through receive_stock, which is the only way total stock grows.
_EXTERNAL = "external"


def _balance(db: Database, item_id: int, location: str, customer_id: int | None) -> int:
    row = db.query_one(
        "SELECT quantity FROM stock_balances"
        " WHERE item_id = ? AND location = ? AND customer_id = ?",
        (item_id, location, customer_id or 0),
    )
    return int(row["quantity"]) if row else 0


def _apply(db: Database, item_id: int, location: str, customer_id: int | None, delta: int) -> int:
    new_quantity = _balance(db, item_id, location, customer_id) + delta
    if new_quantity < 0:
        raise ConflictError(
            f"insufficient stock in {location}: have"
            f" {_balance(db, item_id, location, customer_id)}, need {-delta}"
        )
    db.execute(
        "INSERT INTO stock_balances (item_id, location, customer_id, quantity)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(item_id, location, customer_id)"
        " DO UPDATE SET quantity = excluded.quantity",
        (item_id, location, customer_id or 0, new_quantity),
    )
    return new_quantity


def _record(
    db: Database,
    actor: str,
    item_id: int,
    source: str,
    target: str,
    customer_id: int | None,
    quantity: int,
    reason: str,
) -> None:
    db.execute(
        "INSERT INTO stock_movements (item_id, from_location, to_location,"
        " customer_id, quantity, reason, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            item_id,
            source,
            target,
            customer_id,
            quantity,
            optional_text(reason, "reason", 200) or "move",
            actor,
            utc_now(),
        ),
    )


def receive_stock(
    db: Database, actor: str, item_code: str, quantity: int, reason: str = "purchase"
) -> Row:
    """Bring new stock into the plant pool (the only way totals grow)."""
    actor = require_actor(actor)
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
        item = get_item(db, item_code)
        if item["status"] == "retired":
            raise ConflictError(f"item {item_code} is retired")
        _apply(db, int(item["id"]), "plant", None, quantity)
        _record(db, actor, int(item["id"]), _EXTERNAL, "plant", None, quantity, reason)
        db.audit(actor, "stock.receive", "item", int(item["id"]), {"quantity": quantity})
    return stock_summary(db, item_code)[0]


def move_stock(
    db: Database,
    actor: str,
    item_code: str,
    source: str,
    target: str,
    quantity: int,
    customer_code: str | None = None,
    reason: str = "move",
) -> Row:
    actor = require_actor(actor)
    source = require_choice(source, LOCATIONS, "source location")
    target = require_choice(target, LOCATIONS, "target location")
    if source == target:
        raise ValidationError("source and target locations must differ")
    if source == "retired":
        raise ConflictError("retired stock cannot move back into circulation")
    require_int(quantity, "quantity", 1, 1000000)
    with db.write():
        item = get_item(db, item_code)
        customer_id: int | None = None
        if "customer" in (source, target):
            if not customer_code:
                raise ValidationError("a customer is required for customer-site stock")
            customer_id = int(get_customer(db, customer_code)["id"])
        _apply(
            db, int(item["id"]), source, customer_id if source == "customer" else None, -quantity
        )
        _apply(db, int(item["id"]), target, customer_id if target == "customer" else None, quantity)
        _record(db, actor, int(item["id"]), source, target, customer_id, quantity, reason)
        db.audit(
            actor,
            "stock.move",
            "item",
            int(item["id"]),
            {"from": source, "to": target, "quantity": quantity},
        )
    return stock_summary(db, item_code)[0]


def adjust_stock(
    db: Database,
    actor: str,
    item_code: str,
    location: str,
    delta: int,
    customer_code: str | None = None,
    reason: str = "stocktake",
) -> Row:
    """Correct a pool by a signed delta after a physical count.

    Adjustments are how losses surface, so the reason is mandatory in
    practice: it lands in both the movement ledger and the audit trail.
    """
    actor = require_actor(actor)
    location = require_choice(location, LOCATIONS, "location")
    if delta == 0:
        raise ValidationError("adjustment delta must not be zero")
    require_int(abs(delta), "quantity", 1, 1000000)
    with db.write():
        item = get_item(db, item_code)
        customer_id: int | None = None
        if location == "customer":
            if not customer_code:
                raise ValidationError("a customer is required for customer-site stock")
            customer_id = int(get_customer(db, customer_code)["id"])
        _apply(db, int(item["id"]), location, customer_id, delta)
        source, target = (location, _EXTERNAL) if delta < 0 else (_EXTERNAL, location)
        _record(db, actor, int(item["id"]), source, target, customer_id, abs(delta), reason)
        db.audit(
            actor,
            "stock.adjust",
            "item",
            int(item["id"]),
            {"location": location, "delta": delta, "reason": reason},
        )
    return stock_summary(db, item_code)[0]


def stock_summary(db: Database, item_code: str | None = None) -> list[Row]:
    """Per-item totals across pools, with the pool breakdown as columns."""
    return db.query(
        "SELECT i.code AS item_code, i.name AS item_name,"
        " COALESCE(SUM(b.quantity), 0) AS total,"
        " COALESCE(SUM(CASE WHEN b.location = 'plant' THEN b.quantity END), 0) AS plant,"
        " COALESCE(SUM(CASE WHEN b.location = 'customer' THEN b.quantity END), 0)"
        "   AS customer,"
        " COALESCE(SUM(CASE WHEN b.location = 'transit' THEN b.quantity END), 0)"
        "   AS transit,"
        " COALESCE(SUM(CASE WHEN b.location = 'wash' THEN b.quantity END), 0) AS wash,"
        " COALESCE(SUM(CASE WHEN b.location = 'repair' THEN b.quantity END), 0)"
        "   AS repair,"
        " COALESCE(SUM(CASE WHEN b.location = 'retired' THEN b.quantity END), 0)"
        "   AS retired"
        " FROM items i LEFT JOIN stock_balances b ON b.item_id = i.id"
        " WHERE (? IS NULL OR i.code = ?)"
        " GROUP BY i.id ORDER BY i.code",
        (item_code, item_code),
    )


def customer_stock(db: Database, customer_code: str) -> list[Row]:
    customer = get_customer(db, customer_code)
    return db.query(
        "SELECT i.code AS item_code, b.quantity FROM stock_balances b"
        " JOIN items i ON i.id = b.item_id"
        " WHERE b.location = 'customer' AND b.customer_id = ? AND b.quantity != 0"
        " ORDER BY i.code",
        (customer["id"],),
    )


def list_movements(db: Database, item_code: str | None = None, limit: int = 100) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT m.id, i.code AS item_code, m.from_location, m.to_location,"
        " cu.code AS customer_code, m.quantity, m.reason, m.actor, m.created_at"
        " FROM stock_movements m JOIN items i ON i.id = m.item_id"
        " LEFT JOIN customers cu ON cu.id = m.customer_id"
        " WHERE (? IS NULL OR i.code = ?)"
        " ORDER BY m.id DESC LIMIT ?",
        (item_code, item_code, limit),
    )
