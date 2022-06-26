"""Purchase orders: the commitment to buy, before goods or invoices.

An order is drafted from the supplier catalogue (prices snapshot at
order time, so a later catalogue change cannot rewrite what was
agreed), approved by a second person, then sent. Expected delivery
defaults from the supplier lead time. Lines know whether they replenish
a consumable (quantity in packs, stock in base units) or linen items.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.suppliers import get_supplier_product, require_active_supplier

PO_STATUSES = ("draft", "approved", "sent", "partially_received", "received", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("sent", "cancelled"),
    "sent": ("partially_received", "received", "cancelled"),
    "partially_received": ("received", "cancelled"),
    "received": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT po.*, s.code AS supplier_code, s.name AS supplier_name,"
    " p.code AS plant_code,"
    " COALESCE(SUM(l.quantity * l.unit_price_cents), 0) AS total_cents,"
    " COUNT(l.id) AS lines"
    " FROM purchase_orders po JOIN suppliers s ON s.id = po.supplier_id"
    " LEFT JOIN plants p ON p.id = po.plant_id"
    " LEFT JOIN purchase_order_lines l ON l.purchase_order_id = po.id"
)


@mutation
def create_purchase_order(
    db: Database,
    actor: str,
    code: str,
    supplier_code: str,
    plant_code: str | None = None,
    ordered_on: str | None = None,
    expected_on: str | None = None,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "purchase order code")
    supplier = require_active_supplier(db, supplier_code)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ordered = v.parse_date(ordered_on, "order date") if ordered_on else None
    expected = v.parse_date(expected_on, "expected date") if expected_on else None
    if ordered and expected is None:
        expected = ordered + timedelta(days=int(supplier["lead_time_days"]))
    if ordered and expected and expected < ordered:
        raise ConflictError("expected delivery must not be before the order date")
    ensure_new_code(db, "purchase_orders", code, "purchase order")
    cursor = db.execute(
        "INSERT INTO purchase_orders (code, supplier_id, plant_id, ordered_on, expected_on,"
        " created_by, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            supplier["id"],
            plant_id,
            ordered.isoformat() if ordered else None,
            expected.isoformat() if expected else None,
            actor,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    order_id = int(cursor.lastrowid or 0)
    db.audit(actor, "purchase_order.create", "purchase_order", order_id, {"code": code})
    return get_purchase_order(db, code)


def get_purchase_order(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SELECT} WHERE po.code = ? GROUP BY po.id",
        code,
        "purchase order",
        "purchase order code",
    )


def list_purchase_orders(
    db: Database, status: str | None = None, supplier_code: str | None = None, limit: int = 500
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, PO_STATUSES, "status")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR po.status = ?) AND (? IS NULL OR s.code = ?)"
        " GROUP BY po.id ORDER BY po.id DESC LIMIT ?",
        (status, status, supplier_code, supplier_code, v.require_int(limit, "limit", 1, 10000)),
    )


def list_po_lines(db: Database, code: str) -> list[Row]:
    order = get_purchase_order(db, code)
    return db.query(
        "SELECT l.*, c.code AS consumable_code, i.code AS item_code,"
        " l.quantity * l.unit_price_cents AS amount_cents,"
        " l.quantity - l.received_quantity AS outstanding_quantity"
        " FROM purchase_order_lines l"
        " LEFT JOIN consumables c ON c.id = l.consumable_id"
        " LEFT JOIN items i ON i.id = l.item_id"
        " WHERE l.purchase_order_id = ? ORDER BY l.sku",
        (order["id"],),
    )


@mutation
def add_po_line(db: Database, actor: str, code: str, sku: str, quantity: int) -> Row:
    order = get_purchase_order(db, code)
    if order["status"] != "draft":
        raise StateError(f"purchase order {code} is {order['status']}; lines are frozen")
    product = get_supplier_product(db, str(order["supplier_code"]), sku)
    if product["status"] != "active":
        raise StateError(f"sku {sku} is retired in the supplier catalogue")
    v.require_int(quantity, "quantity", 1, 1000000)
    if quantity < int(product["min_order_quantity"]):
        raise ConflictError(f"sku {sku} has a minimum order of {product['min_order_quantity']}")
    if db.query_one(
        "SELECT id FROM purchase_order_lines WHERE purchase_order_id = ? AND sku = ?",
        (order["id"], sku),
    ):
        raise ConflictError(f"purchase order {code} already has a line for {sku}")
    db.execute(
        "INSERT INTO purchase_order_lines (purchase_order_id, sku, name, consumable_id,"
        " item_id, quantity, unit_price_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            order["id"],
            sku,
            product["name"],
            product["consumable_id"],
            product["item_id"],
            quantity,
            product["unit_price_cents"],
        ),
    )
    db.audit(
        actor,
        "purchase_order.line",
        "purchase_order",
        int(order["id"]),
        {"sku": sku, "quantity": quantity},
    )
    return get_purchase_order(db, code)


@mutation
def approve_purchase_order(db: Database, actor: str, code: str) -> Row:
    order = get_purchase_order(db, code)
    check_transition(str(order["status"]), "approved", _TRANSITIONS, "purchase order", code)
    if int(order["lines"]) == 0:
        raise ConflictError(f"purchase order {code} has no lines to approve")
    if actor == order["created_by"]:
        raise ConflictError(
            "the person who created a purchase order cannot approve it;"
            " approval needs a second person"
        )
    db.execute(
        "UPDATE purchase_orders SET status = 'approved', approved_by = ? WHERE id = ?",
        (actor, order["id"]),
    )
    db.audit(actor, "purchase_order.approve", "purchase_order", int(order["id"]), {"code": code})
    return get_purchase_order(db, code)


@mutation
def send_purchase_order(db: Database, actor: str, code: str, ordered_on: str | None = None) -> Row:
    order = get_purchase_order(db, code)
    check_transition(str(order["status"]), "sent", _TRANSITIONS, "purchase order", code)
    ordered = v.parse_date(ordered_on, "order date") if ordered_on else None
    expected = order["expected_on"]
    if ordered and not expected:
        supplier = db.query_one(
            "SELECT lead_time_days FROM suppliers WHERE id = ?", (order["supplier_id"],)
        )
        lead = int(supplier["lead_time_days"]) if supplier else 0
        expected = (ordered + timedelta(days=lead)).isoformat()
    db.execute(
        "UPDATE purchase_orders SET status = 'sent',"
        " ordered_on = COALESCE(?, ordered_on), expected_on = ? WHERE id = ?",
        (ordered.isoformat() if ordered else None, expected, order["id"]),
    )
    db.audit(actor, "purchase_order.send", "purchase_order", int(order["id"]), {"code": code})
    return get_purchase_order(db, code)


@mutation
def cancel_purchase_order(db: Database, actor: str, code: str, reason: str = "") -> Row:
    order = get_purchase_order(db, code)
    check_transition(str(order["status"]), "cancelled", _TRANSITIONS, "purchase order", code)
    received = db.query_one(
        "SELECT COALESCE(SUM(received_quantity), 0) AS n FROM purchase_order_lines"
        " WHERE purchase_order_id = ?",
        (order["id"],),
    )
    if received and int(received["n"]) > 0:
        raise ConflictError(
            f"purchase order {code} has goods received against it; it cannot be cancelled"
        )
    db.execute(
        "UPDATE purchase_orders SET status = 'cancelled', notes = ? WHERE id = ?",
        (v.optional_text(reason, "reason") or order["notes"], order["id"]),
    )
    db.audit(actor, "purchase_order.cancel", "purchase_order", int(order["id"]), {"code": code})
    return get_purchase_order(db, code)


def overdue_purchase_orders(db: Database, as_of: str) -> list[Row]:
    """Sent orders past their expected date and not fully received."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{_SELECT} WHERE po.status IN ('sent', 'partially_received')"
        " AND po.expected_on IS NOT NULL AND po.expected_on < ?"
        " GROUP BY po.id ORDER BY po.expected_on",
        (on.isoformat(),),
    )
    return [
        {**row, "days_overdue": (on - v.parse_date(str(row["expected_on"]))).days} for row in rows
    ]
