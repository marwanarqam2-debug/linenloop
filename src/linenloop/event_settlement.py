"""Event settlement: pieces out, pieces back, and the bill.

Delivery and return counts are incremental and bounded by what
was ordered and delivered -- a return can never exceed the pieces
that left the plant. Completion either settles every delivered
piece (returned, damaged, or lost) or explicitly declares the
unreturned balance lost; there is no quiet write-off. The bill is
then arithmetic over settled counts at snapshot prices, issued
once, paid exactly, or voided by a second person and reissued.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.event_orders import _TRANSITIONS, get_event
from linenloop.hospitality_common import move_status, require_count
from linenloop.records import check_transition


def _line_for(order: Row, item_code: str) -> Row:
    lines: list[Row] = order["lines"]
    for line in lines:
        if line["item_code"] == item_code:
            return line
    raise ValidationError(f"event {order['code']} has no line for item {item_code}")


@mutation
def record_delivery(
    db: Database, actor: str, event_code: str, item_code: str, quantity: int
) -> Row:
    order = get_event(db, event_code)
    if order["status"] not in ("confirmed", "setup"):
        raise StateError(
            f"event {event_code} is {order['status']}; delivery records in confirmed/setup"
        )
    line = _line_for(order, item_code)
    require_count(quantity, "quantity", 1, 1000000)
    if int(line["delivered_qty"]) + quantity > int(line["quantity"]):
        raise ValidationError(
            f"delivering {quantity} would exceed the {line['quantity']} ordered"
            f" for {item_code} ({line['delivered_qty']} already delivered)"
        )
    db.execute(
        "UPDATE event_order_lines SET delivered_qty = delivered_qty + ? WHERE id = ?",
        (quantity, line["id"]),
    )
    db.audit(
        actor,
        "event_order.deliver",
        "event_order",
        int(order["id"]),
        {"code": event_code, "item": item_code, "quantity": quantity},
    )
    return get_event(db, event_code)


@mutation
def record_return(
    db: Database,
    actor: str,
    event_code: str,
    item_code: str,
    returned: int,
    damaged: int,
    lost: int,
) -> Row:
    order = get_event(db, event_code)
    if order["status"] not in ("in_service", "teardown"):
        raise StateError(
            f"event {event_code} is {order['status']}; returns record in service/teardown"
        )
    line = _line_for(order, item_code)
    require_count(returned, "returned", 0, 1000000)
    require_count(damaged, "damaged", 0, 1000000)
    require_count(lost, "lost", 0, 1000000)
    if returned + damaged + lost == 0:
        raise ValidationError("a return must move at least one piece")
    settled = int(line["returned_qty"]) + int(line["damaged_qty"]) + int(line["lost_qty"])
    if settled + returned + damaged + lost > int(line["delivered_qty"]):
        raise ValidationError(
            f"settling {returned + damaged + lost} would exceed the"
            f" {line['delivered_qty']} delivered for {item_code}"
            f" ({settled} already settled)"
        )
    db.execute(
        "UPDATE event_order_lines SET returned_qty = returned_qty + ?,"
        " damaged_qty = damaged_qty + ?, lost_qty = lost_qty + ? WHERE id = ?",
        (returned, damaged, lost, line["id"]),
    )
    db.audit(
        actor,
        "event_order.return",
        "event_order",
        int(order["id"]),
        {
            "code": event_code,
            "item": item_code,
            "returned": returned,
            "damaged": damaged,
            "lost": lost,
        },
    )
    return get_event(db, event_code)


@mutation
def advance_event(
    db: Database, actor: str, code: str, target: str, declare_unreturned_lost: bool = False
) -> Row:
    """Move an event along setup -> in service -> teardown -> completed."""
    order = get_event(db, code)
    if target not in ("setup", "in_service", "teardown", "completed"):
        raise ValidationError(f"advance target must be a service stage: {target!r}")
    check_transition(str(order["status"]), target, _TRANSITIONS, "event order", code)
    if target == "in_service":
        undelivered = [
            line for line in order["lines"] if int(line["delivered_qty"]) < int(line["quantity"])
        ]
        if undelivered:
            names = ", ".join(str(line["item_code"]) for line in undelivered)
            raise StateError(f"event {code} starts with undelivered lines: {names}")
    if target == "completed":
        pending = db.query_one(
            "SELECT COUNT(*) AS n FROM event_tasks WHERE order_id = ?"
            " AND status = 'pending' AND kind IN ('teardown', 'collection')",
            (order["id"],),
        )
        if pending and int(pending["n"]) > 0:
            raise StateError(f"event {code} has {pending['n']} pending teardown/collection task(s)")
        for line in order["lines"]:
            settled = int(line["returned_qty"]) + int(line["damaged_qty"]) + int(line["lost_qty"])
            outstanding = int(line["delivered_qty"]) - settled
            if outstanding > 0:
                if not declare_unreturned_lost:
                    raise StateError(
                        f"event {code} has {outstanding} unreturned {line['item_code']};"
                        " settle them or declare them lost"
                    )
                db.execute(
                    "UPDATE event_order_lines SET lost_qty = lost_qty + ? WHERE id = ?",
                    (outstanding, line["id"]),
                )
    move_status(db, actor, "event_orders", "event_order", order, code, target, _TRANSITIONS)
    return get_event(db, code)


def outstanding_returns(db: Database, as_of: str | None = None) -> list[Row]:
    """Delivered-but-unsettled pieces on events in service or later."""
    rows = db.query(
        "SELECT o.code AS event_code, o.event_date, o.status, o.venue,"
        " c.code AS customer_code, i.code AS item_code, l.delivered_qty,"
        " l.returned_qty, l.damaged_qty, l.lost_qty,"
        " l.delivered_qty - l.returned_qty - l.damaged_qty - l.lost_qty AS outstanding"
        " FROM event_order_lines l JOIN event_orders o ON o.id = l.order_id"
        " JOIN customers c ON c.id = o.customer_id"
        " JOIN items i ON i.id = l.item_id"
        " WHERE o.status IN ('in_service', 'teardown')"
        " AND l.delivered_qty > l.returned_qty + l.damaged_qty + l.lost_qty"
        " ORDER BY o.event_date, o.code, i.code"
    )
    if as_of is not None:
        day = v.parse_date(as_of, "as of").isoformat()
        rows = [row for row in rows if str(row["event_date"]) <= day]
    return rows
