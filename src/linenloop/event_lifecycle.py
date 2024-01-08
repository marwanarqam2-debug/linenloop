"""Event confirmation and cancellation.

Confirmation holds the venue window against every other open
event at the site and creates the four appointments; cancellation
prices the fee from the same estimate the bill would settle.
Drafting and pricing live in :mod:`linenloop.event_orders`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.event_orders import _TRANSITIONS, estimate_cents, get_event, venue_conflicts
from linenloop.hospitality_common import derived_code, move_status, require_count


@mutation
def confirm_event(db: Database, actor: str, code: str, crew_size: int = 2) -> Row:
    order = get_event(db, code)
    if order["status"] != "draft":
        raise StateError(f"event {code} is {order['status']}; only draft confirms")
    if not order["lines"]:
        raise StateError(f"event {code} has no linen lines; nothing to confirm")
    require_count(crew_size, "crew size", 1, 100)
    conflicts = venue_conflicts(db, order)
    if conflicts:
        first = conflicts[0]
        raise ConflictError(
            f"venue {order['venue']} is held by {first['code']}"
            f" {first['setup_at']}..{first['teardown_at']}"
        )
    move_status(db, actor, "event_orders", "event_order", order, code, "confirmed", _TRANSITIONS)
    _create_event_tasks(db, order, crew_size)
    return get_event(db, code)


def cancellation_fee_bps(days_before: int) -> int:
    """Fee share of the estimate, stepping up as the date closes in."""
    if days_before >= 30:
        return 0
    if days_before >= 14:
        return 2500
    if days_before >= 7:
        return 5000
    return 10000


@mutation
def cancel_event(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    order = get_event(db, code)
    cancelled_on = v.parse_date(on, "cancelled on")
    reason = v.require_text(reason, "reason")
    if order["status"] not in ("draft", "confirmed"):
        raise StateError(f"event {code} is {order['status']}; it can no longer cancel")
    days_before = (v.parse_date(str(order["event_date"])) - cancelled_on).days
    fee = 0
    if order["status"] == "confirmed":
        fee = (estimate_cents(order) * cancellation_fee_bps(days_before) + 5000) // 10000
    move_status(
        db,
        actor,
        "event_orders",
        "event_order",
        order,
        code,
        "cancelled",
        _TRANSITIONS,
        extra={
            "cancellation_fee_cents": fee,
            "cancelled_on": cancelled_on.isoformat(),
            "cancel_reason": reason,
        },
        detail={"code": code, "fee_cents": fee, "days_before": days_before},
    )
    db.execute(
        "UPDATE event_tasks SET status = 'cancelled' WHERE order_id = ? AND status = 'pending'",
        (order["id"],),
    )
    return get_event(db, code)


def _create_event_tasks(db: Database, order: Row, crew_size: int) -> None:
    """The four fixed appointments a confirmed event creates.

    Delivery rides the setup window and collection the teardown
    window; each is its own task because different crews own them
    and either can slip without the other moving.
    """
    plan = (
        ("delivery", str(order["setup_at"])),
        ("setup", str(order["setup_at"])),
        ("teardown", str(order["teardown_at"])),
        ("collection", str(order["teardown_at"])),
    )
    for kind, scheduled_at in plan:
        db.execute(
            "INSERT INTO event_tasks (code, order_id, kind, scheduled_at, crew_size,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                derived_code(db, "event_tasks", "TSK"),
                order["id"],
                kind,
                scheduled_at,
                crew_size,
                utc_now(),
            ),
        )
