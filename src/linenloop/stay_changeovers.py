"""Changeovers: swapping a unit's linen between occupants.

A changeover is the operational heart of the round: one crew,
one unit, one window between check-out and check-in, an exact
par of sets from an active pack, and a quoted charge that
already carries the season's peak uplift so the charge run
later bills what was quoted, not what the price became. Two
conflicts are refused at scheduling: the same unit double-booked
in an overlapping window, and the same crew double-booked
anywhere -- a crew cannot strip two lodges at once. A turnover
tied to a booking lands on its departure day and a mid-stay swap
inside its span, so the schedule cannot drift from the
occupancy it serves. Completion records the sets actually
delivered; a shortfall is reported, never silently absorbed.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status, stamp
from linenloop.stay_bookings import require_booking_unit
from linenloop.stay_common import peak_charge_cents, require_count, require_no_overlap
from linenloop.stay_packs import require_pack_for_unit
from linenloop.stay_properties import require_active_unit
from linenloop.stay_seasons import peak_bps_on

CHANGEOVER_KINDS = ("turnover", "mid_stay", "move_in", "move_out", "deep_clean")
CHANGEOVER_STATUSES = ("scheduled", "in_progress", "completed", "cancelled", "missed")
_CHANGEOVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("in_progress", "cancelled", "missed"),
    "in_progress": ("cancelled",),
    "completed": (),
    "cancelled": (),
    "missed": (),
}
_CHANGEOVER_SELECT = (
    "SELECT x.*, u.code AS unit_code, u.unit_kind AS unit_kind,"
    " p.code AS property_code, p.kind AS property_kind, pk.code AS pack_code,"
    " b.code AS booking_code FROM stay_changeovers x"
    " JOIN stay_units u ON u.id = x.unit_id"
    " JOIN stay_properties p ON p.id = u.property_id"
    " JOIN stay_packs pk ON pk.id = x.pack_id"
    " LEFT JOIN stay_bookings b ON b.id = x.booking_id"
)


def _window_minutes(start: str, end: str) -> int:
    start_h, start_m = (int(part) for part in start.split(":"))
    end_h, end_m = (int(part) for part in end.split(":"))
    return (end_h * 60 + end_m) - (start_h * 60 + start_m)


@mutation
def add_changeover(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    pack_code: str,
    scheduled_on: str,
    window_start: str,
    window_end: str,
    crew_code: str,
    kind: str = "turnover",
    booking_code: str = "",
) -> Row:
    """Schedule a changeover at exact par and a peak-quoted charge."""
    unit = require_active_unit(db, unit_code)
    pack = require_pack_for_unit(db, pack_code, unit)
    changeover_kind = v.require_choice(kind, CHANGEOVER_KINDS, "changeover kind")
    if changeover_kind in ("move_in", "move_out") and unit["property_kind"] != "student_hall":
        raise ValidationError(
            f"a {changeover_kind} changeover belongs in a student hall,"
            f" not {unit['property_kind']} property {unit['property_code']}"
        )
    day = v.parse_date(scheduled_on, "scheduled on")
    start = v.require_time(window_start, "window start")
    end = v.require_time(window_end, "window end")
    minutes = _window_minutes(start, end)
    if minutes <= 0:
        raise ValidationError("the changeover window ends after it starts")
    if minutes > 12 * 60:
        raise ValidationError(f"a changeover window spans at most 12 hours: {minutes} minutes")
    booking_id: int | None = None
    if booking_code.strip():
        booking = require_booking_unit(db, booking_code.strip(), unit)
        if booking["status"] in ("cancelled", "no_show"):
            raise StateError(
                f"booking {booking_code} is {booking['status']}; it needs no changeover"
            )
        if changeover_kind in ("turnover", "move_out") and day.isoformat() != str(
            booking["departs_on"]
        ):
            raise ValidationError(
                f"a {changeover_kind} for booking {booking_code} lands on its"
                f" departure {booking['departs_on']}, not {day.isoformat()}"
            )
        if changeover_kind == "mid_stay" and not (
            str(booking["arrives_on"]) < day.isoformat() < str(booking["departs_on"])
        ):
            raise ValidationError(
                f"a mid-stay changeover for booking {booking_code} falls inside"
                f" {booking['arrives_on']} to {booking['departs_on']}"
            )
        booking_id = int(booking["id"])
    require_no_overlap(
        db,
        "SELECT code FROM stay_changeovers WHERE unit_id = ?"
        " AND status IN ('scheduled', 'in_progress') AND scheduled_on = ?"
        " AND window_start < ? AND ? < window_end ORDER BY code LIMIT 1",
        (unit["id"], day.isoformat(), end, start),
        f"unit {unit_code} already has a changeover in that window",
    )
    crew = v.require_code(crew_code, "crew code")
    require_no_overlap(
        db,
        "SELECT code FROM stay_changeovers WHERE crew_code = ?"
        " AND status IN ('scheduled', 'in_progress') AND scheduled_on = ?"
        " AND window_start < ? AND ? < window_end ORDER BY code LIMIT 1",
        (crew, day.isoformat(), end, start),
        f"crew {crew} is already booked in that window",
    )
    sets_required = int(pack["par_sets"])
    peak_bps = peak_bps_on(db, int(unit["property_id"]), day)
    quoted = peak_charge_cents(sets_required * int(pack["price_cents"]), peak_bps)
    code = v.require_code(code, "changeover code")
    create_coded(
        db,
        actor,
        "stay_changeovers",
        "stay_changeover",
        "stay changeover",
        {
            "code": code,
            "unit_id": int(unit["id"]),
            "booking_id": booking_id,
            "pack_id": int(pack["id"]),
            "kind": changeover_kind,
            "scheduled_on": day.isoformat(),
            "window_start": start,
            "window_end": end,
            "crew_code": crew,
            "sets_required": sets_required,
            "quoted_charge_cents": quoted,
            "peak_bps": peak_bps,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_changeover(db, code)


def get_changeover(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CHANGEOVER_SELECT, code, "stay changeover")


def list_changeovers(
    db: Database,
    unit_code: str | None = None,
    status: str | None = None,
    crew_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHANGEOVER_STATUSES)
    return list_select(
        db,
        _CHANGEOVER_SELECT,
        "x.scheduled_on, x.window_start, x.code",
        limit,
        ("u.code", unit_code or None),
        ("x.status", cleaned),
        ("x.crew_code", crew_code or None),
    )


@mutation
def set_changeover_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Start, cancel or mark missed; completion has its own verb."""
    changeover = get_changeover(db, code)
    if status.strip().lower() == "completed":
        raise ValidationError(
            "completing a changeover records actual sets: use changeover-complete"
        )
    move_status(
        db,
        actor,
        "stay_changeovers",
        "stay_changeover",
        "stay changeover",
        changeover,
        status,
        _CHANGEOVER_TRANSITIONS,
    )
    return get_changeover(db, code)


@mutation
def complete_changeover(
    db: Database,
    actor: str,
    code: str,
    actual_sets: int,
    completed_on: str,
) -> Row:
    """Complete a changeover, reporting any par shortfall exactly."""
    changeover = get_changeover(db, code)
    if changeover["status"] not in ("scheduled", "in_progress"):
        raise StateError(
            f"changeover {code} is {changeover['status']}; only a scheduled or"
            " in-progress changeover completes"
        )
    actual = require_count(actual_sets, "actual sets", 0, 100)
    day = v.parse_date(completed_on, "completed on")
    if day.isoformat() < str(changeover["scheduled_on"]):
        raise ValidationError(
            f"changeover {code} cannot complete {day.isoformat()} before its"
            f" scheduled {changeover['scheduled_on']}"
        )
    db.execute(
        "UPDATE stay_changeovers SET status = 'completed', actual_sets = ?,"
        " completed_on = ? WHERE id = ?",
        (actual, day.isoformat(), changeover["id"]),
    )
    db.audit(
        actor,
        "stay_changeover.complete",
        "stay_changeover",
        int(changeover["id"]),
        {
            "code": code,
            "actual_sets": actual,
            "sets_required": int(changeover["sets_required"]),
            "completed_on": day.isoformat(),
        },
    )
    result = get_changeover(db, code)
    result["shortfall_sets"] = max(0, int(result["sets_required"]) - actual)
    result["late_days"] = (day - v.parse_date(str(result["scheduled_on"]))).days
    return result
