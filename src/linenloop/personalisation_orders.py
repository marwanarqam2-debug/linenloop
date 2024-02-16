"""Personalisation orders: artwork applied to named garments.

An order is against one approved spec and one item, for one
customer, with lines naming the piece and/or wearer each garment
belongs to and the exact text to apply. The total -- setup once,
unit price per garment -- is computed from the lines at submission
and then frozen: approval, production and completion never reprice
agreed work. Approval is second-person, rejection needs a reason,
and a piece already on an open order cannot be promised twice.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop import workwear_common as w
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.items import get_item
from linenloop.personalisation_specs import OPEN_ORDER_STATUSES, active_spec
from linenloop.pieces import get_piece
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
)

ORDER_STATUSES = (
    "draft",
    "pending_approval",
    "approved",
    "in_production",
    "completed",
    "rejected",
    "cancelled",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("pending_approval", "cancelled"),
    "pending_approval": ("approved", "rejected", "cancelled"),
    "approved": ("in_production", "cancelled"),
    "in_production": ("completed",),
    "completed": (),
    "rejected": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT o.*, s.code AS spec_code, cu.code AS customer_code,"
    " i.code AS item_code, ct.code AS contract_code"
    " FROM personalisation_orders o"
    " JOIN personalisation_specs s ON s.id = o.spec_id"
    " JOIN customers cu ON cu.id = o.customer_id"
    " JOIN items i ON i.id = o.item_id"
    " LEFT JOIN contracts ct ON ct.id = o.contract_id"
)
_LINE_SELECT = (
    "SELECT l.*, p.tag AS piece_tag, wr.code AS wearer_code"
    " FROM personalisation_order_lines l"
    " LEFT JOIN pieces p ON p.id = l.piece_id"
    " LEFT JOIN wearers wr ON wr.id = l.wearer_id"
)


def _lines(db: Database, order_id: int) -> list[Row]:
    return db.query(_LINE_SELECT + " WHERE l.order_id = ? ORDER BY l.id", (order_id,))


def _garments(db: Database, order_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(quantity), 0) AS n"
        " FROM personalisation_order_lines WHERE order_id = ?",
        (order_id,),
    )
    return int(row["n"]) if row else 0


@mutation
def create_order(
    db: Database,
    actor: str,
    code: str,
    spec_code: str,
    item_code: str,
    due_on: str,
    contract_code: str | None = None,
    logo_ref: str = "",
) -> Row:
    """Open a draft order against an active spec.

    The customer comes from the spec -- artwork approved for one
    customer is never applied to another's garments by naming a
    different customer here. A logo method (print/transfer/label
    with no text capacity) needs a stated logo reference at order
    time if the spec carries no text.
    """
    code = v.require_code(code)
    ensure_new_code(db, "personalisation_orders", code, "personalisation order")
    spec = active_spec(db, spec_code)
    customer_code = str(spec["customer_code"])
    w.active_customer(db, customer_code)
    item = get_item(db, item_code)
    if item["status"] != "active":
        raise StateError(f"item {item_code} is retired")
    contract = (
        w.contract_of_customer(db, contract_code, customer_code)
        if contract_code is not None
        else None
    )
    logo_ref = v.optional_text(logo_ref, "logo reference", 200)
    if int(spec["max_chars"]) == 0 and not logo_ref:
        raise ValidationError(f"spec {spec_code} carries no text; a logo reference is required")
    due = w.parse_day(due_on, "due date")
    cursor = db.execute(
        "INSERT INTO personalisation_orders (code, spec_id, customer_id,"
        " item_id, contract_id, logo_ref, due_on, requested_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            spec["id"],
            spec["customer_id"],
            item["id"],
            contract["id"] if contract else None,
            logo_ref,
            due.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "personalisation_order.create",
        "personalisation_order",
        int(cursor.lastrowid or 0),
        {"code": code, "spec": spec_code, "item": item_code},
    )
    return get_order(db, code)


def get_order(db: Database, code: str) -> Row:
    order = fetch_by_code(
        db, _SELECT + " WHERE o.code = ?", code, "personalisation order", "order code"
    )
    order["lines"] = _lines(db, int(order["id"]))
    order["garments"] = _garments(db, int(order["id"]))
    return order


def list_orders(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, ORDER_STATUSES)
    return list_select(
        db, _SELECT, "o.code", limit, ("cu.code", customer_code), ("o.status", status)
    )


@mutation
def add_order_line(
    db: Database,
    actor: str,
    code: str,
    text_content: str = "",
    piece_tag: str | None = None,
    wearer_code: str | None = None,
    quantity: int = 1,
) -> Row:
    """Add one garment line to a draft order.

    A line names a piece, a wearer, or both; a line naming neither
    is anonymous stock and must say how many. A named piece is
    exactly one garment, must be the order's item, and must not
    already sit on another open order.
    """
    order = get_order(db, code)
    if order["status"] != "draft":
        raise StateError(f"order {code} is {order['status']}; lines change only in draft")
    spec = active_spec(db, str(order["spec_code"]))
    text = v.optional_text(text_content, "text content", 200)
    if len(text) > int(spec["max_chars"]):
        raise ValidationError(
            f"text is {len(text)} characters; spec {order['spec_code']}"
            f" holds at most {spec['max_chars']}"
        )
    if int(spec["max_chars"]) > 0 and not text and not order["logo_ref"]:
        raise ValidationError("line needs text content or the order needs a logo reference")
    quantity = w.require_count(quantity, "quantity", 1, 10000)
    piece_id: int | None = None
    wearer_id: int | None = None
    if piece_tag is not None:
        if quantity != 1:
            raise ValidationError("a named piece is exactly one garment")
        piece = get_piece(db, piece_tag)
        if int(piece["item_id"]) != int(order["item_id"]):
            raise StateError(
                f"piece {piece_tag} is item {piece['item_code']}, not {order['item_code']}"
            )
        if piece["status"] in ("lost", "retired"):
            raise StateError(f"piece {piece_tag} is {piece['status']}")
        clash = db.query_one(
            "SELECT o.code FROM personalisation_order_lines l"
            " JOIN personalisation_orders o ON o.id = l.order_id"
            " WHERE l.piece_id = ? AND o.status IN (?, ?, ?, ?)",
            (piece["id"], *OPEN_ORDER_STATUSES),
        )
        if clash is not None:
            raise ConflictError(f"piece {piece_tag} is already on open order {clash['code']}")
        piece_id = int(piece["id"])
    if wearer_code is not None:
        wearer = w.wearer_of_customer(db, wearer_code, str(order["customer_code"]))
        wearer_id = int(wearer["id"])
    cursor = db.execute(
        "INSERT INTO personalisation_order_lines"
        " (order_id, piece_id, wearer_id, text_content, quantity)"
        " VALUES (?, ?, ?, ?, ?)",
        (order["id"], piece_id, wearer_id, text, quantity),
    )
    db.audit(
        actor,
        "personalisation_order.line",
        "personalisation_order",
        int(order["id"]),
        {"code": code, "line_id": int(cursor.lastrowid or 0), "quantity": quantity},
    )
    return get_order(db, code)


@mutation
def set_order_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    reason: str = "",
    completed_on: str | None = None,
) -> Row:
    """Submit, approve, reject, produce, complete or cancel an order.

    Submission freezes the total from the lines. Approval and
    rejection are second-person decisions; rejection and
    cancellation state their reason. Completion states its date,
    which may not precede submission evidence (the due date is a
    promise, not a floor, so early completion is allowed).
    """
    status = v.require_choice(status, ORDER_STATUSES, "status")
    order = get_order(db, code)
    check_transition(str(order["status"]), status, _TRANSITIONS, "order", code)
    reason = v.optional_text(reason, "decision reason")
    total = int(order["total_cents"])
    if status == "pending_approval":
        garments = int(order["garments"])
        if garments == 0:
            raise StateError(f"order {code} has no lines; nothing to submit")
        spec = active_spec(db, str(order["spec_code"]))
        total = int(spec["setup_cents"]) + int(spec["unit_cents"]) * garments
    if status in ("approved", "rejected") and actor == order["requested_by"]:
        raise StateError(f"order {code} must be decided by someone other than its requester")
    if status in ("rejected", "cancelled") and not reason:
        raise ValidationError(f"{status} orders must state a reason")
    completed: str | None = None
    if status == "completed":
        if completed_on is None:
            raise StateError("completing an order needs a stated completion date")
        completed = w.parse_day(completed_on, "completed date").isoformat()
    elif completed_on is not None:
        raise ValidationError("a completion date only applies when completing")
    db.execute(
        "UPDATE personalisation_orders SET status = ?, total_cents = ?,"
        " approved_by = CASE WHEN ? = 'approved' THEN ? ELSE approved_by END,"
        " decision_reason = ?, completed_on = ? WHERE id = ?",
        (status, total, status, actor, reason, completed, order["id"]),
    )
    db.audit(
        actor,
        "personalisation_order.status",
        "personalisation_order",
        int(order["id"]),
        {"code": code, "from": order["status"], "to": status, "total_cents": total},
    )
    return get_order(db, code)


def order_backlog(db: Database, as_of: str) -> list[Row]:
    """Open orders due by ``as_of`` or overdue, earliest due first."""
    day = w.parse_day(as_of, "as of")
    rows = db.query(
        _SELECT + " WHERE o.status IN (?, ?, ?, ?) AND o.due_on <= ? ORDER BY o.due_on, o.code",
        (*OPEN_ORDER_STATUSES, day.isoformat()),
    )
    for row in rows:
        row["days_late"] = (day - w.parse_day(str(row["due_on"]), "due")).days
    return rows


def customer_personalisation_spend(db: Database, customer_code: str) -> Row:
    """Agreed personalisation totals by status for one customer."""
    w.active_customer(db, customer_code)
    rows = db.query(
        "SELECT o.status, COUNT(*) AS orders,"
        " COALESCE(SUM(o.total_cents), 0) AS total_cents"
        " FROM personalisation_orders o"
        " JOIN customers cu ON cu.id = o.customer_id"
        " WHERE cu.code = ? GROUP BY o.status ORDER BY o.status",
        (customer_code,),
    )
    return {
        "customer_code": customer_code,
        "by_status": rows,
        "committed_cents": sum(
            int(row["total_cents"])
            for row in rows
            if row["status"] in ("approved", "in_production", "completed")
        ),
    }
