"""Consumer orders: wash-and-fold and friends, prepaid exactly.

An order snapshots the store tax rate at placement. Lines price
the subtotal; a points burn discounts it (one cent per point,
whole hundreds, at least 500, at most half the subtotal) before
tax; tax is the basis-point share of the discounted subtotal,
rounded once. Payment is exact and may split across cash through
the open till, card with a reference, and subscription credits at
the plan's credit value -- never more than the amount due, so an
order cannot be overpaid into a hidden liability. Cash and card
payments earn loyalty points; credit payments do not, the credits
were already bought. Washing starts only when paid in full.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.retail_common import (
    ORDER_KINDS,
    ORDER_SERVICES,
    ORDER_STATUSES,
    audit,
    bps_of,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    parse_day,
    require_cents,
    require_count,
    stamp,
)
from linenloop.retail_members import require_active_member
from linenloop.retail_stores import get_store, require_active_store

_SELECT = (
    "SELECT x.*, m.code AS member_code, s.code AS store_code"
    " FROM retail_orders x"
    " JOIN retail_members m ON m.id = x.member_id"
    " JOIN retail_stores s ON s.id = x.store_id"
)
_TRANSITIONS = {
    "placed": ("received", "cancelled"),
    "received": ("washing", "cancelled"),
    "washing": ("ready",),
    "ready": ("collected",),
    "collected": (),
    "cancelled": (),
}


def get_order_row(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "order")


def recompute_order(db: Database, order: Row) -> Row:
    lines = db.query(
        "SELECT COALESCE(SUM(line_total_cents), 0) AS total"
        " FROM retail_order_lines WHERE order_id = ?",
        (order["id"],),
    )
    subtotal = int(lines[0]["total"]) if lines else 0
    discount = int(order["discount_cents"])
    tax = bps_of(subtotal - discount, int(order["tax_bps"]))
    total = subtotal - discount + tax
    db.execute(
        "UPDATE retail_orders SET subtotal_cents = ?, tax_cents = ?, total_cents = ? WHERE id = ?",
        (subtotal, tax, total, order["id"]),
    )
    return get_order_row(db, str(order["code"]))


def get_order(db: Database, code: str) -> dict[str, object]:
    """One order with lines, payments and the exact amount due."""
    order = get_order_row(db, code)
    lines = db.query(
        "SELECT * FROM retail_order_lines WHERE order_id = ? ORDER BY id",
        (order["id"],),
    )
    payments = db.query(
        "SELECT * FROM retail_order_payments WHERE order_id = ? ORDER BY id",
        (order["id"],),
    )
    due = int(order["total_cents"]) - int(order["paid_cents"])
    return {
        **order,
        "lines": lines,
        "payments": payments,
        "amount_due_cents": due,
        "paid_in_full": int(order["total_cents"]) > 0 and due == 0,
        "net_paid_cents": int(order["paid_cents"]) - int(order["refunded_cents"]),
    }


def list_orders(
    db: Database,
    store_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ORDER_STATUSES)
    store_id = get_store(db, store_code)["id"] if store_code else None
    return list_rows(db, _SELECT, "x.code", limit, ("x.store_id", store_id), ("x.status", cleaned))


@mutation
def add_order(
    db: Database,
    actor: str,
    code: str,
    member_code: str,
    store_code: str,
    kind: str,
    placed_on: str,
    promised_on: str,
) -> dict[str, object]:
    """Place a consumer order, snapshotting the store tax rate."""
    code = v.require_code(code, "order code")
    member = require_active_member(db, member_code)
    store = require_active_store(db, store_code)
    placed = parse_day(placed_on, "placed on")
    promised = parse_day(promised_on, "promised on")
    if promised < placed:
        raise ValidationError("an order cannot be promised before it is placed")
    create_row(
        db,
        actor,
        "retail_orders",
        "retail_order",
        "order",
        {
            "code": code,
            "member_id": member["id"],
            "store_id": store["id"],
            "kind": v.require_choice(kind, ORDER_KINDS, "order kind"),
            "status": "placed",
            "placed_on": placed_on.strip(),
            "promised_on": promised_on.strip(),
            "tax_bps": store["tax_bps"],
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "member": member_code, "store": store_code},
    )
    return get_order(db, code)


@mutation
def add_order_line(
    db: Database,
    actor: str,
    code: str,
    service: str,
    description: str,
    qty: int,
    unit_cents: int,
    weight_grams: int = 0,
) -> dict[str, object]:
    """Add a priced line while the order is still being placed."""
    order = get_order_row(db, code)
    if order["status"] != "placed":
        raise StateError(f"order {code} is {order['status']}; lines freeze once received")
    if int(order["paid_cents"]) > 0 or int(order["discount_cents"]) > 0:
        raise StateError(f"order {code} already has payment or discount; lines are frozen")
    count = require_count(qty, "quantity", 1)
    unit = require_cents(unit_cents, "unit price", 1)
    insert_child_row(
        db,
        "retail_order_lines",
        {
            "order_id": order["id"],
            "service": v.require_choice(service, ORDER_SERVICES, "service"),
            "description": v.require_text(description, "description"),
            "qty": count,
            "weight_grams": require_count(weight_grams, "weight grams", 0),
            "unit_cents": unit,
            "line_total_cents": count * unit,
        },
    )
    audit(
        db,
        actor,
        "retail_order.line_add",
        "retail_order",
        int(order["id"]),
        {"code": code, "service": service.strip().lower(), "qty": count},
    )
    recompute_order(db, order)
    return get_order(db, code)


@mutation
def set_order_status(
    db: Database, actor: str, code: str, status: str, reason: str = ""
) -> dict[str, object]:
    """Advance the lifecycle; washing needs payment in full."""
    status = v.require_choice(status, ORDER_STATUSES, "status")
    order = get_order_row(db, code)
    current = str(order["status"])
    if status == current:
        raise StateError(f"order {code} is already {status}")
    if status not in _TRANSITIONS[current]:
        raise StateError(f"order {code} cannot move from {current} to {status}")
    if status == "received" and int(order["subtotal_cents"]) <= 0:
        raise StateError(f"order {code} has no lines; nothing to receive")
    if status == "washing" and int(order["paid_cents"]) < int(order["total_cents"]):
        due = int(order["total_cents"]) - int(order["paid_cents"])
        raise StateError(f"order {code} still owes {due} cents; consumer orders prepay")
    if status == "cancelled":
        if not reason.strip():
            raise ValidationError("cancelling an order needs a reason")
        if int(order["paid_cents"]) > int(order["refunded_cents"]):
            raise StateError(f"order {code} holds unrefunded payment; refund it before cancelling")
    db.execute(
        "UPDATE retail_orders SET status = ?, cancelled_reason = ? WHERE id = ?",
        (
            status,
            v.optional_text(reason, "reason", 500) if status == "cancelled" else "",
            order["id"],
        ),
    )
    audit(
        db,
        actor,
        "retail_order.status",
        "retail_order",
        int(order["id"]),
        {"code": code, "from": current, "to": status},
    )
    return get_order(db, code)
