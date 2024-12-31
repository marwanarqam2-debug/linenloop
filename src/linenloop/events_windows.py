"""Delivery and collection windows against the event schedule.

A window is a promise about a loading bay. Delivery must finish
before the event starts and collection must begin after it ends --
linen arriving through a festival crowd, or leaving during the
headline set, is the failure this round exists to prevent -- and
neither may be planned more than 72 hours from the event, when the
site is not yet (or no longer) the venue's to promise. Windows at
one venue may overlap only up to its loading-bay count, and never
inside another live event at that venue. A completed window that
overruns its end prices the overrun by the venue's late fee per
started hour, exactly.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.events_bookings import get_booking
from linenloop.events_common import (
    LIVE_BOOKING_STATUSES,
    WINDOW_KINDS,
    WINDOW_STATUSES,
    audit,
    ceil_div,
    create_row,
    get_row,
    list_rows,
    moment_text,
    parse_moment,
    require_span,
    stamp,
)
from linenloop.events_venues import get_venue
from linenloop.records import check_transition

_SELECT = (
    "SELECT x.*, b.code AS booking_code, v.code AS venue_code"
    " FROM events_windows x JOIN events_bookings b ON b.id = x.booking_id"
    " JOIN events_venues v ON v.id = b.venue_id"
)
_TRANSITIONS = {
    "planned": ("confirmed", "completed", "missed", "cancelled"),
    "confirmed": ("completed", "missed", "cancelled"),
    "completed": (),
    "missed": (),
    "cancelled": (),
}
_LIVE = ",".join(f"'{status}'" for status in LIVE_BOOKING_STATUSES)
MAX_LEAD_HOURS = 72
MAX_WINDOW_HOURS = 12


def get_window(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "event window")


def list_windows(
    db: Database, booking_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, WINDOW_STATUSES)
    booking_id = int(get_booking(db, booking_code)["id"]) if booking_code else None
    return list_rows(
        db,
        _SELECT,
        "x.window_start, x.code",
        limit,
        ("x.booking_id", booking_id),
        ("x.status", cleaned),
    )


def _check_schedule(booking: Row, kind: str, start: datetime, end: datetime) -> None:
    event_start = parse_moment(str(booking["starts_at"]), "event start")
    event_end = parse_moment(str(booking["ends_at"]), "event end")
    if end - start > timedelta(hours=MAX_WINDOW_HOURS):
        raise ValidationError(f"a window spans at most {MAX_WINDOW_HOURS} hours")
    if kind == "delivery":
        if end > event_start:
            raise ValidationError(
                f"delivery window must end by the event start {booking['starts_at']}"
            )
        if start < event_start - timedelta(hours=MAX_LEAD_HOURS):
            raise ValidationError(
                f"delivery window opens more than {MAX_LEAD_HOURS} hours before the event"
            )
    else:
        if start < event_end:
            raise ValidationError(
                f"collection window must start at or after the event end {booking['ends_at']}"
            )
        if end > event_end + timedelta(hours=MAX_LEAD_HOURS):
            raise ValidationError(
                f"collection window closes more than {MAX_LEAD_HOURS} hours after the event"
            )


def _check_bays(db: Database, booking: Row, start: str, end: str) -> None:
    venue = get_venue(db, str(booking["venue_code"]))
    overlapping = db.query_one(
        "SELECT COUNT(*) AS n FROM events_windows w"
        " JOIN events_bookings b ON b.id = w.booking_id"
        " WHERE b.venue_id = ? AND w.status IN ('planned','confirmed')"
        " AND w.window_start < ? AND ? < w.window_end",
        (booking["venue_id"], end, start),
    )
    used = int(overlapping["n"]) if overlapping else 0
    if used >= int(venue["loading_bays"]):
        raise ConflictError(
            f"venue {booking['venue_code']} has {venue['loading_bays']} loading bay(s),"
            f" all promised in that span"
        )
    during = db.query_one(
        f"SELECT code FROM events_bookings WHERE venue_id = ? AND id <> ?"  # noqa: S608
        f" AND status IN ({_LIVE}) AND starts_at < ? AND ? < ends_at ORDER BY starts_at",
        (booking["venue_id"], booking["id"], end, start),
    )
    if during:
        raise ConflictError(
            f"window falls inside live event {during['code']} at {booking['venue_code']}"
        )


@mutation
def plan_window(
    db: Database,
    actor: str,
    code: str,
    booking_code: str,
    kind: str,
    window_start: str,
    window_end: str,
    crew: str = "",
) -> Row:
    """Plan a delivery or collection window for a live-able booking."""
    code = v.require_code(code, "window code")
    kind = v.require_choice(kind, WINDOW_KINDS, "window kind")
    booking = get_booking(db, booking_code)
    if booking["status"] in ("settled", "cancelled", "collected"):
        raise StateError(
            f"booking {booking_code} is {booking['status']}; no new windows belong on it"
        )
    start, end = require_span(window_start, window_end, "window")
    _check_schedule(booking, kind, start, end)
    _check_bays(db, booking, moment_text(start), moment_text(end))
    create_row(
        db,
        actor,
        "events_windows",
        "events_window",
        "event window",
        {
            "code": code,
            "booking_id": booking["id"],
            "kind": kind,
            "window_start": moment_text(start),
            "window_end": moment_text(end),
            "status": "planned",
            "crew": v.optional_text(crew, "crew", 100),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "booking": booking_code, "kind": kind},
    )
    return get_window(db, code)


@mutation
def set_window_status(db: Database, actor: str, code: str, status: str, actual_at: str = "") -> Row:
    """Confirm, complete, miss or cancel a window.

    Completion stamps the actual moment; overrunning the window
    end prices late minutes into the booking's late fees at the
    venue rate per started hour. A delivery completed after the
    event started, or a collection completed before it ended, is
    refused: the schedule rule is about what happened, not only
    what was planned.
    """
    status = v.require_choice(status, WINDOW_STATUSES, "status")
    window = get_window(db, code)
    check_transition(str(window["status"]), status, _TRANSITIONS, "event window", code)
    late_minutes = 0
    late_fee = 0
    actual_text = ""
    if status == "completed":
        if not actual_at.strip():
            raise ValidationError("completing a window needs --actual-at")
        actual = parse_moment(actual_at, "actual at")
        booking = get_booking(db, str(window["booking_code"]))
        if window["kind"] == "delivery" and actual > parse_moment(
            str(booking["starts_at"]), "event start"
        ):
            raise StateError(
                f"delivery for {window['booking_code']} completed after the event started"
            )
        if window["kind"] == "collection" and actual < parse_moment(
            str(booking["ends_at"]), "event end"
        ):
            raise StateError(
                f"collection for {window['booking_code']} completed before the event ended"
            )
        actual_text = moment_text(actual)
        overrun = actual - parse_moment(str(window["window_end"]), "window end")
        if overrun > timedelta(0):
            late_minutes = int(overrun.total_seconds() // 60)
            venue = get_venue(db, str(window["venue_code"]))
            late_fee = ceil_div(late_minutes, 60) * int(venue["late_fee_cents_per_hour"])
            db.execute(
                "UPDATE events_bookings SET late_fees_cents = late_fees_cents + ? WHERE id = ?",
                (late_fee, window["booking_id"]),
            )
    db.execute(
        "UPDATE events_windows SET status = ?, actual_at = ?,"
        " late_minutes = ?, late_fee_cents = ? WHERE id = ?",
        (status, actual_text, late_minutes, late_fee, window["id"]),
    )
    audit(
        db,
        actor,
        "events_window.status",
        "events_window",
        int(window["id"]),
        {
            "code": code,
            "from": window["status"],
            "to": status,
            "late_minutes": late_minutes,
            "late_fee_cents": late_fee,
        },
    )
    return get_window(db, code)


def window_board(db: Database, venue_code: str, on_date: str) -> dict[str, object]:
    """One venue-day of windows, with missed and late flags."""
    venue = get_venue(db, venue_code)
    day = v.parse_date(on_date, "on")
    rows = db.query(
        "SELECT w.code, w.kind, w.window_start, w.window_end, w.status,"
        " w.actual_at, w.late_minutes, w.late_fee_cents, b.code AS booking_code"
        " FROM events_windows w JOIN events_bookings b ON b.id = w.booking_id"
        " WHERE b.venue_id = ? AND substr(w.window_start, 1, 10) = ?"
        " ORDER BY w.window_start, w.code",
        (venue["id"], day.isoformat()),
    )
    problems = [row for row in rows if row["status"] == "missed" or int(row["late_minutes"]) > 0]
    return {
        "venue_code": venue_code,
        "on_date": day.isoformat(),
        "loading_bays": venue["loading_bays"],
        "windows": rows,
        "problem_windows": len(problems),
        "late_fees_cents": sum(int(row["late_fee_cents"]) for row in rows),
        "has_problems": bool(problems),
    }
