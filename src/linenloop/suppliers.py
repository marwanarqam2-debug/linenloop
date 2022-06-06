"""Suppliers: who the plant buys chemicals, packaging and linen from.

A supplier carries the commercial defaults purchasing needs -- payment
terms that set invoice due dates and a lead time that sets expected
delivery -- plus a product catalogue mapping their SKUs onto our
consumables and linen items, with pack quantities so a price per drum
becomes a cost per millilitre without mental arithmetic at receipt.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.items import get_item
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

SUPPLIER_STATUSES = ("active", "suspended", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}


@mutation
def add_supplier(
    db: Database,
    actor: str,
    code: str,
    name: str,
    email: str = "",
    phone: str = "",
    address: str = "",
    payment_terms_days: int = 30,
    lead_time_days: int = 7,
) -> Row:
    code = v.require_code(code, "supplier code")
    ensure_new_code(db, "suppliers", code, "supplier")
    cursor = db.execute(
        "INSERT INTO suppliers (code, name, email, phone, address, payment_terms_days,"
        " lead_time_days, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_email(email),
            v.optional_text(phone, "phone", 50),
            v.optional_text(address, "address"),
            v.require_int(payment_terms_days, "payment terms days", 0, 365),
            v.require_int(lead_time_days, "lead time days", 0, 365),
            utc_now(),
        ),
    )
    supplier_id = int(cursor.lastrowid or 0)
    db.audit(actor, "supplier.add", "supplier", supplier_id, {"code": code})
    return get_supplier(db, code)


def get_supplier(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM suppliers WHERE code = ?", code, "supplier", "supplier code"
    )


def require_active_supplier(db: Database, code: str) -> Row:
    supplier = get_supplier(db, code)
    if supplier["status"] != "active":
        raise StateError(f"supplier {code} is {supplier['status']}; ordering is closed")
    return supplier


def list_suppliers(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, SUPPLIER_STATUSES, "status")
    return db.query(
        "SELECT s.*, COUNT(DISTINCT p.id) AS products,"
        " COUNT(DISTINCT po.id) AS purchase_orders,"
        " COALESCE(SUM(CASE WHEN inv.status IN ('received', 'matched', 'approved')"
        "   THEN inv.amount_cents END), 0) AS payable_cents"
        " FROM suppliers s"
        " LEFT JOIN supplier_products p ON p.supplier_id = s.id AND p.status = 'active'"
        " LEFT JOIN purchase_orders po ON po.supplier_id = s.id"
        " LEFT JOIN supplier_invoices inv ON inv.supplier_id = s.id"
        " WHERE (? IS NULL OR s.status = ?) GROUP BY s.id ORDER BY s.code LIMIT ?",
        (status, status, v.require_int(limit, "limit", 1, 10000)),
    )


@mutation
def set_supplier_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, SUPPLIER_STATUSES, "status")
    supplier = get_supplier(db, code)
    check_transition(str(supplier["status"]), status, _TRANSITIONS, "supplier", code)
    if status == "closed":
        open_orders = db.query_one(
            "SELECT COUNT(*) AS n FROM purchase_orders WHERE supplier_id = ?"
            " AND status IN ('draft', 'approved', 'sent', 'partially_received')",
            (supplier["id"],),
        )
        if open_orders and int(open_orders["n"]) > 0:
            raise ConflictError(f"supplier {code} has {open_orders['n']} open purchase order(s)")
    db.execute("UPDATE suppliers SET status = ? WHERE id = ?", (status, supplier["id"]))
    db.audit(actor, "supplier.status", "supplier", int(supplier["id"]), {"to": status})
    return get_supplier(db, code)


@mutation
def add_supplier_product(
    db: Database,
    actor: str,
    supplier_code: str,
    sku: str,
    name: str,
    unit_price_cents: int,
    unit: str = "each",
    consumable_code: str | None = None,
    item_code: str | None = None,
    pack_quantity: int = 1,
    min_order_quantity: int = 1,
) -> Row:
    supplier = require_active_supplier(db, supplier_code)
    sku = v.require_code(sku, "sku")
    if consumable_code and item_code:
        raise ConflictError("a supplier product maps to a consumable or an item, not both")
    consumable_id = None
    if consumable_code:
        consumable = fetch_by_code(
            db,
            "SELECT * FROM consumables WHERE code = ?",
            consumable_code,
            "consumable",
            "consumable code",
        )
        consumable_id = int(consumable["id"])
    item_id = int(get_item(db, item_code)["id"]) if item_code else None
    if db.query_one(
        "SELECT id FROM supplier_products WHERE supplier_id = ? AND sku = ?",
        (supplier["id"], sku),
    ):
        raise ConflictError(f"supplier {supplier_code} already lists sku {sku}")
    cursor = db.execute(
        "INSERT INTO supplier_products (supplier_id, sku, name, unit, unit_price_cents,"
        " consumable_id, item_id, pack_quantity, min_order_quantity, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            supplier["id"],
            sku,
            v.require_text(name, "name"),
            v.require_text(unit, "unit", 30),
            v.require_int(unit_price_cents, "unit price", 0, 100000000),
            consumable_id,
            item_id,
            v.require_int(pack_quantity, "pack quantity", 1, 10000000),
            v.require_int(min_order_quantity, "minimum order quantity", 1, 1000000),
            utc_now(),
        ),
    )
    product_id = int(cursor.lastrowid or 0)
    db.audit(actor, "supplier.product_add", "supplier_product", product_id, {"sku": sku})
    return get_supplier_product(db, supplier_code, sku)


_PRODUCT_SELECT = (
    "SELECT p.*, s.code AS supplier_code, c.code AS consumable_code,"
    " i.code AS item_code,"
    " CAST(p.unit_price_cents AS REAL) / p.pack_quantity AS cost_per_unit_cents"
    " FROM supplier_products p JOIN suppliers s ON s.id = p.supplier_id"
    " LEFT JOIN consumables c ON c.id = p.consumable_id"
    " LEFT JOIN items i ON i.id = p.item_id"
)


def get_supplier_product(db: Database, supplier_code: str, sku: str) -> Row:
    row = db.query_one(
        f"{_PRODUCT_SELECT} WHERE s.code = ? AND p.sku = ?",
        (v.require_code(supplier_code, "supplier code"), v.require_code(sku, "sku")),
    )
    if row is None:
        raise NotFoundError(f"supplier {supplier_code} does not list sku {sku}")
    return row


def list_supplier_products(db: Database, supplier_code: str) -> list[Row]:
    get_supplier(db, supplier_code)
    return db.query(
        f"{_PRODUCT_SELECT} WHERE s.code = ? ORDER BY p.sku",
        (supplier_code,),
    )


def cheapest_source(db: Database, consumable_code: str) -> list[Row]:
    """Active offers for a consumable, cheapest cost per unit first."""
    return db.query(
        f"{_PRODUCT_SELECT} WHERE c.code = ? AND p.status = 'active'"
        " AND s.status = 'active' ORDER BY cost_per_unit_cents, s.code",
        (v.require_code(consumable_code, "consumable code"),),
    )
