"""Bookings: who occupies an apartment or park unit, and when.

A booking holds one unit for the nights from arrival up to but
not including departure, so the next guest may arrive the day
the previous one leaves and the changeover sits between them.
Overlap is refused against every live booking of the unit, the
party must fit the unit's sleeps, and a holiday park booking
must fall inside an open season -- a pitch in a shut park is
not a stay. Student halls refuse bookings outright: their rooms
are let on term contracts, and mixing the two occupancies on
one room is how a resident arrives to find a guest in their bed.
Check-in and check-out are dated moves inside the booked span,
so the record shows who was actually in the unit, not only who
was expected.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp
from linenloop.stay_common import require_count, require_no_overlap
from linenloop.stay_properties import get_unit, require_active_unit
from linenloop.stay_seasons import require_park_season

BOOKING_CHANNELS = ("direct", "agent", "operator", "university")
BOOKING_STATUSES = ("reserved", "checked_in", "checked_out", "cancelled", "no_show")
_BOOKING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reserved": ("checked_in", "cancelled", "no_show"),
    "checked_in": ("checked_out",),
    "checked_out": (),
    "cancelled": (),
    "no_show": (),
}
_BOOKING_SELECT = (
    "SELECT x.*, u.code AS unit_code, u.unit_kind AS unit_kind,"
    " u.sleeps AS sleeps, p.code AS property_code, p.kind AS property_kind,"
    " p.id AS property_id FROM stay_bookings x"
    " JOIN stay_units u ON u.id = x.unit_id"
    " JOIN stay_properties p ON p.id = u.property_id"
)


def _nights(arrives: date, departs: date) -> int:
    return (departs - arrives).days


@mutation
def add_booking(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    guest_ref: str,
    party_size: int,
    arrives_on: str,
    departs_on: str,
    channel: str = "direct",
) -> Row:
    """Reserve a unit for a party over a span of nights."""
    unit = require_active_unit(db, unit_code)
    if unit["property_kind"] == "student_hall":
        raise StateError(
            f"unit {unit_code} is in a student hall; rooms there are let"
            " on term contracts, not bookings"
        )
    arrives = v.parse_date(arrives_on, "arrives on")
    departs = v.parse_date(departs_on, "departs on")
    nights = _nights(arrives, departs)
    if nights < 1:
        raise ValidationError("a booking departs after it arrives: at least one night")
    if nights > 365:
        raise ValidationError(f"a booking spans at most 365 nights: {nights}")
    party = require_count(party_size, "party size", 1, 50)
    if party > int(unit["sleeps"]):
        raise ValidationError(
            f"party of {party} does not fit unit {unit_code} sleeping {unit['sleeps']}"
        )
    if unit["property_kind"] == "holiday_park":
        require_park_season(
            db,
            int(unit["property_id"]),
            str(unit["property_code"]),
            arrives,
            departs - timedelta(days=1),
        )
    require_no_overlap(
        db,
        "SELECT code FROM stay_bookings WHERE unit_id = ?"
        " AND status IN ('reserved', 'checked_in')"
        " AND arrives_on < ? AND ? < departs_on ORDER BY code LIMIT 1",
        (unit["id"], departs.isoformat(), arrives.isoformat()),
        f"unit {unit_code} is already booked over that span",
    )
    code = v.require_code(code, "booking code")
    create_coded(
        db,
        actor,
        "stay_bookings",
        "stay_booking",
        "stay booking",
        {
            "code": code,
            "unit_id": int(unit["id"]),
            "guest_ref": v.require_code(guest_ref, "guest reference"),
            "party_size": party,
            "arrives_on": arrives.isoformat(),
            "departs_on": departs.isoformat(),
            "channel": v.require_choice(channel, BOOKING_CHANNELS, "booking channel"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return booking_detail(db, code)


def get_booking(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _BOOKING_SELECT, code, "stay booking")


def booking_detail(db: Database, code: str) -> Row:
    booking = get_booking(db, code)
    arrives = date.fromisoformat(str(booking["arrives_on"]))
    departs = date.fromisoformat(str(booking["departs_on"]))
    nights = _nights(arrives, departs)
    return {
        **booking,
        "nights": nights,
        "guest_nights": nights * int(booking["party_size"]),
    }


def list_bookings(
    db: Database,
    unit_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, BOOKING_STATUSES)
    return list_select(
        db,
        _BOOKING_SELECT,
        "x.arrives_on, x.code",
        limit,
        ("u.code", unit_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_booking_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Check in, check out, cancel or no-show, dated where it matters."""
    booking = get_booking(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target in ("checked_in", "checked_out"):
        if not on:
            raise ValidationError(f"moving a booking to {target} needs an --on date")
        day = v.parse_date(on, "moved on")
        arrives = str(booking["arrives_on"])
        departs = str(booking["departs_on"])
        if target == "checked_in" and not arrives <= day.isoformat() < departs:
            raise ValidationError(
                f"check-in {day.isoformat()} is outside the booked span {arrives} to {departs}"
            )
        if target == "checked_out" and not arrives < day.isoformat() <= departs:
            raise ValidationError(
                f"check-out {day.isoformat()} is outside the booked span {arrives} to {departs}"
            )
        extra = {f"{target}_on": day.isoformat()}
    move_status(
        db,
        actor,
        "stay_bookings",
        "stay_booking",
        "stay booking",
        booking,
        status,
        _BOOKING_TRANSITIONS,
        extra=extra,
    )
    return booking_detail(db, code)


def require_booking_unit(db: Database, booking_code: str, unit: Row) -> Row:
    """A booking that belongs to ``unit``, or a loud refusal."""
    booking = get_booking(db, booking_code)
    if int(booking["unit_id"]) != int(unit["id"]):
        raise ValidationError(
            f"booking {booking_code} is for unit {booking['unit_code']}, not {unit['code']}"
        )
    return booking


def unit_of_booking(db: Database, booking_code: str) -> Row:
    """The unit row a booking occupies (for claim cross-checks)."""
    booking = get_booking(db, booking_code)
    return get_unit(db, str(booking["unit_code"]))
