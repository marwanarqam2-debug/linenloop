"""Event bookings: a package, a venue, a public schedule, a deposit.

A booking snapshots its package at expected attendance when it is
created, so later recipe edits never reprice a public commitment.
Confirmation is the gate that makes it live, and it re-checks
everything the draft could not: the venue and customer are active,
attendance fits capacity, no live booking or venue hold overlaps,
and the full required deposit is already held. From there the
state machine is the event's own life -- delivered, in progress,
collected, settled -- each move gated on the windows and counts
that prove it happened, never on an operator's say-so alone.
"""

from __future__ import annotations

from datetime import timedelta
from typing import cast

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.events_common import (
    BOOKING_STATUSES,
    LIVE_BOOKING_STATUSES,
    audit,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    moment_text,
    parse_moment,
    require_count,
    require_span,
    stamp,
)
from linenloop.events_packages import get_package, quote_package
from linenloop.events_venues import get_venue, require_active_venue
from linenloop.records import check_transition

_SELECT = (
    "SELECT x.*, v.code AS venue_code, v.kind AS venue_kind,"
    " cu.code AS customer_code, p.code AS package_code"
    " FROM events_bookings x JOIN events_venues v ON v.id = x.venue_id"
    " JOIN customers cu ON cu.id = x.customer_id"
    " JOIN events_packages p ON p.id = x.package_id"
)
_TRANSITIONS = {
    "draft": ("confirmed", "cancelled"),
    "confirmed": ("delivered", "cancelled"),
    "delivered": ("in_progress",),
    "in_progress": ("collected",),
    "collected": ("settled",),
    "settled": (),
    "cancelled": (),
}
_LIVE = ",".join(f"'{status}'" for status in LIVE_BOOKING_STATUSES)
MAX_EVENT_DAYS = 31


def booking_lines(db: Database, booking_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, i.code AS item_code FROM events_booking_lines l"
        " JOIN items i ON i.id = l.item_id WHERE l.booking_id = ? ORDER BY i.code",
        (booking_id,),
    )


def get_booking(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "event booking")
    row["lines"] = booking_lines(db, int(row["id"]))
    row["charges_total_cents"] = (
        int(row["damage_charges_cents"])
        + int(row["loss_charges_cents"])
        + int(row["late_fees_cents"])
    )
    row["deposit_shortfall_cents"] = max(
        0,
        int(row["deposit_required_cents"])
        - int(row["deposit_held_cents"])
        - int(row["deposit_forfeited_cents"]),
    )
    return row


def list_bookings(
    db: Database,
    venue_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BOOKING_STATUSES)
    venue_id = int(get_venue(db, venue_code)["id"]) if venue_code else None
    return list_rows(
        db,
        _SELECT,
        "x.starts_at, x.code",
        limit,
        ("x.venue_id", venue_id),
        ("x.status", cleaned),
    )


@mutation
def add_booking(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    customer_code: str,
    package_code: str,
    title: str,
    starts_at: str,
    ends_at: str,
    expected_attendance: int,
) -> Row:
    """Draft a booking, snapshotting package lines and totals."""
    code = v.require_code(code, "booking code")
    venue = require_active_venue(db, venue_code)
    customer = get_customer(db, customer_code)
    if customer["status"] != "active":
        raise StateError(f"customer {customer_code} is {customer['status']}; cannot book")
    package = get_package(db, package_code)
    if package["status"] != "active":
        raise StateError(f"package {package_code} is retired; bookings need an active package")
    if venue["kind"] not in package["venue_kind_list"]:
        raise ValidationError(
            f"package {package_code} serves {package['venue_kinds']}, not a {venue['kind']} venue"
        )
    start, end = require_span(starts_at, ends_at, "event")
    if end - start > timedelta(days=MAX_EVENT_DAYS):
        raise ValidationError(f"an event booking spans at most {MAX_EVENT_DAYS} days")
    attendance = require_count(expected_attendance, "expected attendance", 1)
    if attendance > int(venue["capacity"]):
        raise ValidationError(
            f"expected attendance {attendance} exceeds venue {venue_code}"
            f" capacity {venue['capacity']}"
        )
    quote = quote_package(db, package_code, attendance, str(venue["kind"]))
    booking_id = create_row(
        db,
        actor,
        "events_bookings",
        "events_booking",
        "event booking",
        {
            "code": code,
            "venue_id": venue["id"],
            "customer_id": customer["id"],
            "package_id": package["id"],
            "title": v.require_text(title, "title"),
            "starts_at": moment_text(start),
            "ends_at": moment_text(end),
            "expected_attendance": attendance,
            "status": "draft",
            "rental_total_cents": quote["rental_total_cents"],
            "deposit_required_cents": quote["deposit_required_cents"],
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "venue": venue_code, "package": package_code},
    )
    item_ids = {str(line["item_code"]): int(line["item_id"]) for line in package["lines"]}
    quote_lines = cast("list[dict[str, object]]", quote["lines"])
    for line in quote_lines:
        insert_child_row(
            db,
            "events_booking_lines",
            {
                "booking_id": booking_id,
                "item_id": item_ids[str(line["item_code"])],
                "planned_qty": line["planned_qty"],
                "unit_rental_cents": line["unit_rental_cents"],
                "unit_deposit_cents": line["unit_deposit_cents"],
                "unit_replacement_cents": line["unit_replacement_cents"],
                "rental_cents": line["rental_cents"],
                "deposit_cents": line["deposit_cents"],
            },
        )
    return get_booking(db, code)


def schedule_conflicts(db: Database, code: str) -> dict[str, object]:
    """Live bookings and holds overlapping this booking's schedule."""
    booking = get_booking(db, code)
    others = db.query(
        f"SELECT code, title, starts_at, ends_at, status FROM events_bookings"  # noqa: S608
        f" WHERE venue_id = ? AND id <> ? AND status IN ({_LIVE})"
        " AND starts_at < ? AND ? < ends_at ORDER BY starts_at, code",
        (booking["venue_id"], booking["id"], booking["ends_at"], booking["starts_at"]),
    )
    holds = db.query(
        "SELECT code, kind, starts_at, ends_at, reason FROM events_venue_holds"
        " WHERE venue_id = ? AND status = 'active'"
        " AND starts_at < ? AND ? < ends_at ORDER BY starts_at, code",
        (booking["venue_id"], booking["ends_at"], booking["starts_at"]),
    )
    return {
        "booking_code": code,
        "venue_code": booking["venue_code"],
        "starts_at": booking["starts_at"],
        "ends_at": booking["ends_at"],
        "overlapping_bookings": others,
        "overlapping_holds": holds,
        "has_conflicts": bool(others or holds),
    }


def _window_completed(db: Database, booking_id: int, kind: str) -> bool:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM events_windows"
        " WHERE booking_id = ? AND kind = ? AND status = 'completed'",
        (booking_id, kind),
    )
    return bool(row and int(row["n"]))


@mutation
def set_booking_status(
    db: Database, actor: str, code: str, status: str, on: str = "", reason: str = ""
) -> Row:
    """Move a booking through its life, gating each move on proof.

    Confirm needs a clear schedule and the full deposit held;
    delivered and collected need their completed windows (and
    collected needs the collection count); in-progress needs the
    event to have started; settled is reached only through a
    finalised settlement; cancelled needs the deposit released.
    """
    status = v.require_choice(status, BOOKING_STATUSES, "status")
    booking = get_booking(db, code)
    check_transition(str(booking["status"]), status, _TRANSITIONS, "event booking", code)
    if status == "confirmed":
        require_active_venue(db, str(booking["venue_code"]))
        conflicts = schedule_conflicts(db, code)
        if conflicts["has_conflicts"]:
            raise ConflictError(
                f"booking {code} overlaps a live booking or venue hold at"
                f" {booking['venue_code']}; see booking-conflicts"
            )
        if int(booking["deposit_shortfall_cents"]) > 0:
            raise StateError(
                f"booking {code} holds {booking['deposit_held_cents']} of"
                f" {booking['deposit_required_cents']} required deposit cents;"
                " hold the shortfall before confirming"
            )
    elif status == "delivered":
        if not _window_completed(db, int(booking["id"]), "delivery"):
            raise StateError(f"booking {code} has no completed delivery window")
    elif status == "in_progress":
        moment = parse_moment(on, "on") if on else None
        if moment is None:
            raise ValidationError("moving to in_progress needs --on (the event start check)")
        if moment < parse_moment(str(booking["starts_at"]), "event start"):
            raise StateError(f"event {code} has not started at {on}")
    elif status == "collected":
        if not _window_completed(db, int(booking["id"]), "collection"):
            raise StateError(f"booking {code} has no completed collection window")
        if not int(booking["collection_counted"]):
            raise StateError(f"booking {code} has no collection count; count before collecting")
    elif status == "settled":
        raise StateError(f"booking {code} settles through settlement-finalise, not a status move")
    elif status == "cancelled":
        if int(booking["deposit_held_cents"]) > 0:
            raise StateError(
                f"booking {code} still holds {booking['deposit_held_cents']} deposit cents;"
                " release the deposit before cancelling"
            )
        if not reason.strip():
            raise ValidationError("cancelling a booking needs a reason")
    db.execute(
        "UPDATE events_bookings SET status = ?, cancelled_reason = ? WHERE id = ?",
        (
            status,
            reason.strip() if status == "cancelled" else booking["cancelled_reason"],
            booking["id"],
        ),
    )
    audit(
        db,
        actor,
        "events_booking.status",
        "events_booking",
        int(booking["id"]),
        {"code": code, "from": booking["status"], "to": status},
    )
    return get_booking(db, code)
