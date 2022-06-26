"""Goods receipts: what actually arrived against a purchase order.

Receipt is where paper becomes stock: accepted consumable packs enter
the store in base units with a FIFO cost layer at the ordered price,
accepted linen enters the plant pool, and rejected quantities are
recorded with a reason instead of vanishing. Over-receipt is refused --
accepting more than ordered is how invoices for goods never ordered get
paid. The order status follows the lines: partially received until
every line is fulfilled.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.consumables import receive_consumable
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import receive_stock
from linenloop.purchase_orders import get_purchase_order, list_po_lines
from linenloop.records import ensure_new_code, fetch_by_code


@mutation
def record_receipt(
    db: Database,
    actor: str,
    code: str,
    purchase_order_code: str,
    accepted: dict[str, int],
    received_on: str,
    rejected: dict[str, int] | None = None,
    rejection_reason: str = "",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "receipt code")
    order = get_purchase_order(db, purchase_order_code)
    if order["status"] not in ("sent", "partially_received"):
        raise StateError(
            f"purchase order {purchase_order_code} is {order['status']};"
            " goods can only be received against a sent order"
        )
    if not accepted and not rejected:
        raise ValidationError("a receipt must record at least one accepted or rejected line")
    on = v.parse_date(received_on, "received date")
    lines = {str(line["sku"]): line for line in list_po_lines(db, purchase_order_code)}
    rejected = rejected or {}
    for sku in sorted(set(accepted) | set(rejected)):
        if sku not in lines:
            raise ConflictError(f"purchase order {purchase_order_code} has no line for {sku}")
    if any(quantity > 0 for quantity in rejected.values()) and not rejection_reason.strip():
        raise ValidationError("rejected goods need a rejection reason")
    ensure_new_code(db, "goods_receipts", code, "receipt")
    cursor = db.execute(
        "INSERT INTO goods_receipts (code, purchase_order_id, received_on, received_by,"
        " notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (code, order["id"], on.isoformat(), actor, v.optional_text(notes, "notes"), utc_now()),
    )
    receipt_id = int(cursor.lastrowid or 0)
    for sku in sorted(set(accepted) | set(rejected)):
        line = lines[sku]
        accept_qty = v.require_int(accepted.get(sku, 0), f"accepted {sku}", 0, 1000000)
        reject_qty = v.require_int(rejected.get(sku, 0), f"rejected {sku}", 0, 1000000)
        outstanding = int(line["outstanding_quantity"])
        if accept_qty > outstanding:
            raise ConflictError(
                f"accepting {accept_qty} of {sku} exceeds the {outstanding}"
                " still outstanding on the order"
            )
        db.execute(
            "INSERT INTO goods_receipt_lines (receipt_id, purchase_order_line_id,"
            " quantity_accepted, quantity_rejected, rejection_reason)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                receipt_id,
                line["id"],
                accept_qty,
                reject_qty,
                v.optional_text(rejection_reason, "rejection reason") if reject_qty else "",
            ),
        )
        if accept_qty:
            db.execute(
                "UPDATE purchase_order_lines SET received_quantity ="
                " received_quantity + ? WHERE id = ?",
                (accept_qty, line["id"]),
            )
            _stock_accepted(db, actor, order, line, accept_qty, code, on.isoformat())
    _refresh_order_status(db, int(order["id"]))
    db.audit(
        actor,
        "receipt.record",
        "goods_receipt",
        receipt_id,
        {"code": code, "purchase_order": purchase_order_code},
    )
    return get_receipt(db, code)


def _stock_accepted(
    db: Database, actor: str, order: Row, line: Row, packs: int, receipt_code: str, on: str
) -> None:
    product = db.query_one(
        "SELECT pack_quantity FROM supplier_products WHERE supplier_id = ? AND sku = ?",
        (order["supplier_id"], line["sku"]),
    )
    pack_quantity = int(product["pack_quantity"]) if product else 1
    if line["consumable_code"]:
        receive_consumable(
            db,
            actor,
            str(line["consumable_code"]),
            packs * pack_quantity,
            total_cost_cents=packs * int(line["unit_price_cents"]),
            plant_code=order["plant_code"],
            reference=receipt_code,
            received_on=on,
        )
    elif line["item_code"]:
        receive_stock(
            db,
            actor,
            str(line["item_code"]),
            packs * pack_quantity,
            reason=f"purchase receipt {receipt_code}",
            plant_code=order["plant_code"],
        )


def _refresh_order_status(db: Database, order_id: int) -> None:
    row = db.query_one(
        "SELECT COALESCE(SUM(quantity), 0) AS ordered,"
        " COALESCE(SUM(received_quantity), 0) AS received"
        " FROM purchase_order_lines WHERE purchase_order_id = ?",
        (order_id,),
    )
    ordered = int(row["ordered"]) if row else 0
    received = int(row["received"]) if row else 0
    status = "received" if received >= ordered else "partially_received"
    db.execute("UPDATE purchase_orders SET status = ? WHERE id = ?", (status, order_id))


def get_receipt(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT r.*, po.code AS purchase_order_code FROM goods_receipts r"
        " JOIN purchase_orders po ON po.id = r.purchase_order_id WHERE r.code = ?",
        code,
        "receipt",
        "receipt code",
    )


def list_receipts(db: Database, purchase_order_code: str | None = None) -> list[Row]:
    return db.query(
        "SELECT r.*, po.code AS purchase_order_code,"
        " COALESCE(SUM(l.quantity_accepted), 0) AS accepted,"
        " COALESCE(SUM(l.quantity_rejected), 0) AS rejected"
        " FROM goods_receipts r JOIN purchase_orders po ON po.id = r.purchase_order_id"
        " LEFT JOIN goods_receipt_lines l ON l.receipt_id = r.id"
        " WHERE (? IS NULL OR po.code = ?) GROUP BY r.id ORDER BY r.received_on, r.code",
        (purchase_order_code, purchase_order_code),
    )


def list_receipt_lines(db: Database, code: str) -> list[Row]:
    receipt = get_receipt(db, code)
    return db.query(
        "SELECT l.*, po.sku, po.name FROM goods_receipt_lines l"
        " JOIN purchase_order_lines po ON po.id = l.purchase_order_line_id"
        " WHERE l.receipt_id = ? ORDER BY po.sku",
        (receipt["id"],),
    )
