"""Event billing: issuing, paying and voiding the settled bill.

The bill is arithmetic over settled counts at snapshot prices --
package base, fees, rental on delivered pieces, replacement on
lost, damage fee on damaged -- issued once per event, paid
exactly, or voided by a second person so it can be reissued.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.event_orders import get_event
from linenloop.hospitality_common import (
    audit_create,
    move_status,
    require_bps,
    require_cents,
    require_count,
)
from linenloop.money import tax_cents
from linenloop.records import ensure_new_code, fetch_by_code, list_select

PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque")
BILL_STATUSES = ("issued", "paid", "void")
_BILL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("paid", "void"),
    "paid": (),
    "void": (),
}
_BILL_SELECT = (
    "SELECT b.*, o.code AS event_code, c.code AS customer_code"
    " FROM event_bills b JOIN event_orders o ON o.id = b.order_id"
    " JOIN customers c ON c.id = o.customer_id"
)


@mutation
def bill_event(
    db: Database,
    actor: str,
    code: str,
    event_code: str,
    issued_on: str,
    due_days: int,
    tax_bps: int,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "event_bills", code, "event bill")
    order = get_event(db, event_code)
    if order["status"] != "completed":
        raise StateError(f"event {event_code} is {order['status']}; billing needs completed")
    live = db.query_one(
        "SELECT code FROM event_bills WHERE order_id = ? AND status IN ('issued', 'paid')",
        (order["id"],),
    )
    if live:
        raise ConflictError(f"event {event_code} already has live bill {live['code']}")
    issued = v.parse_date(issued_on, "issued on")
    require_count(due_days, "due days", 0, 365)
    require_bps(tax_bps, "tax bps")
    lines: list[tuple[str, int | None, str, int, int]] = []

    def add(kind: str, item_id: int | None, description: str, qty: int, unit: int) -> None:
        if qty > 0 and unit > 0:
            lines.append((kind, item_id, description, qty, unit))

    add(
        "package_base",
        None,
        "package base per guest",
        int(order["guests"]),
        int(order["base_price_cents"]),
    )
    add("setup_fee", None, "setup fee", 1, int(order["setup_fee_cents"]))
    add("teardown_fee", None, "teardown fee", 1, int(order["teardown_fee_cents"]))
    for line in order["lines"]:
        add(
            "rental",
            int(line["item_id"]),
            f"rental {line['item_code']}",
            int(line["delivered_qty"]),
            int(line["unit_price_cents"]),
        )
        add(
            "loss",
            int(line["item_id"]),
            f"loss {line['item_code']}",
            int(line["lost_qty"]),
            int(line["replacement_cents"]),
        )
        add(
            "damage",
            int(line["item_id"]),
            f"damage {line['item_code']}",
            int(line["damaged_qty"]),
            int(order["damage_fee_cents"]),
        )
    if not lines:
        raise StateError(f"event {event_code} settles to nothing; no bill to issue")
    subtotal = sum(qty * unit for _k, _i, _d, qty, unit in lines)
    tax = tax_cents(subtotal, tax_bps)
    cursor = db.execute(
        "INSERT INTO event_bills (code, order_id, issued_on, due_on, subtotal_cents,"
        " tax_bps, tax_cents, total_cents, issued_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            order["id"],
            issued.isoformat(),
            (issued + timedelta(days=due_days)).isoformat(),
            subtotal,
            tax_bps,
            tax,
            subtotal + tax,
            actor,
            utc_now(),
        ),
    )
    bill_id = int(cursor.lastrowid or 0)
    for kind, item_id, description, qty, unit in lines:
        db.execute(
            "INSERT INTO event_bill_lines (bill_id, kind, item_id, description,"
            " quantity, unit_price_cents, amount_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (bill_id, kind, item_id, description, qty, unit, qty * unit),
        )
    audit_create(
        db,
        actor,
        "event_bill",
        bill_id,
        {"code": code, "event": event_code, "total_cents": subtotal + tax},
    )
    return get_bill(db, code)


def get_bill(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _BILL_SELECT + " WHERE b.code = ?", code, "event bill")
    row["lines"] = db.query(
        "SELECT l.*, i.code AS item_code FROM event_bill_lines l"
        " LEFT JOIN items i ON i.id = l.item_id WHERE l.bill_id = ? ORDER BY l.id",
        (row["id"],),
    )
    return row


def list_bills(
    db: Database, status: str | None = None, customer_code: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, BILL_STATUSES)
    return list_select(
        db,
        _BILL_SELECT,
        "b.issued_on, b.code",
        limit,
        ("b.status", status),
        ("c.code", customer_code),
    )


@mutation
def pay_bill(
    db: Database, actor: str, code: str, amount_cents: int, paid_on: str, method: str
) -> Row:
    bill = get_bill(db, code)
    require_cents(amount_cents, "payment amount", minimum=1)
    if amount_cents != int(bill["total_cents"]):
        raise ValidationError(
            f"payment {amount_cents} does not settle bill {code}"
            f" total {bill['total_cents']}; partial payment is not recorded here"
        )
    paid = v.parse_date(paid_on, "paid on")
    if paid.isoformat() < str(bill["issued_on"]):
        raise ValidationError("paid on must not be before issued on")
    move_status(
        db,
        actor,
        "event_bills",
        "event_bill",
        bill,
        code,
        "paid",
        _BILL_TRANSITIONS,
        extra={
            "paid_on": paid.isoformat(),
            "payment_method": v.require_choice(method, PAYMENT_METHODS, "method"),
        },
    )
    return get_bill(db, code)


@mutation
def void_bill(db: Database, actor: str, code: str, reason: str) -> Row:
    bill = get_bill(db, code)
    if actor == str(bill["issued_by"]):
        raise StateError(f"bill {code} was issued by {actor}; voiding needs a second person")
    move_status(
        db,
        actor,
        "event_bills",
        "event_bill",
        bill,
        code,
        "void",
        _BILL_TRANSITIONS,
        extra={"void_reason": v.require_text(reason, "reason")},
    )
    return get_bill(db, code)


def event_revenue(db: Database, period_start: str, period_end: str) -> dict[str, Any]:
    """Billed, paid, outstanding and cancellation fees in a period."""
    start, end = v.parse_period(period_start, period_end)
    bills = db.query(
        "SELECT c.code AS customer_code, b.status, SUM(b.total_cents) AS total,"
        " COUNT(*) AS bills FROM event_bills b"
        " JOIN event_orders o ON o.id = b.order_id"
        " JOIN customers c ON c.id = o.customer_id"
        " WHERE b.issued_on BETWEEN ? AND ? GROUP BY c.code, b.status"
        " ORDER BY c.code, b.status",
        (start.isoformat(), end.isoformat()),
    )
    fees = db.query_one(
        "SELECT COALESCE(SUM(cancellation_fee_cents), 0) AS total, COUNT(*) AS events"
        " FROM event_orders WHERE status = 'cancelled'"
        " AND cancelled_on BETWEEN ? AND ? AND cancellation_fee_cents > 0",
        (start.isoformat(), end.isoformat()),
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "by_customer_status": bills,
        "billed_cents": sum(
            int(row["total"]) for row in bills if row["status"] in ("issued", "paid")
        ),
        "paid_cents": sum(int(row["total"]) for row in bills if row["status"] == "paid"),
        "outstanding_cents": sum(int(row["total"]) for row in bills if row["status"] == "issued"),
        "cancellation_fees_cents": int(fees["total"]) if fees else 0,
        "fee_events": int(fees["events"]) if fees else 0,
    }


def overdue_bills(db: Database, as_of: str) -> list[Row]:
    day = v.parse_date(as_of, "as of")
    rows = list_bills(db, status="issued")
    result = []
    for row in rows:
        if str(row["due_on"]) < day.isoformat():
            result.append({**row, "days_overdue": (day - v.parse_date(str(row["due_on"]))).days})
    return result
