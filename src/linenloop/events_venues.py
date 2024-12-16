"""Event and leisure venues: festival sites, stadiums, gyms, spas.

A venue is the place a public schedule happens. Its kind decides
what may book it (a towel package for a stadium is a category
error, not a sale) and whether it carries membership towel depth;
its capacity caps expected attendance; its loading bays cap how
many delivery or collection windows may run at once; its late fee
prices a window that overruns. Venue holds -- maintenance,
exclusive use, site closure -- block confirmation of any booking
that overlaps them, and a hold may not be laid over a live booking.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.events_common import (
    HOLD_KINDS,
    LIVE_BOOKING_STATUSES,
    VENUE_KINDS,
    VENUE_STATUSES,
    create_row,
    get_row,
    list_rows,
    moment_text,
    require_cents,
    require_count,
    require_span,
    stamp,
)
from linenloop.records import check_transition, record_status_change

_SELECT = "SELECT x.* FROM events_venues x"
_HOLD_SELECT = (
    "SELECT x.*, v.code AS venue_code FROM events_venue_holds x"
    " JOIN events_venues v ON v.id = x.venue_id"
)
_TRANSITIONS = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
_LIVE = ",".join(f"'{status}'" for status in LIVE_BOOKING_STATUSES)


@mutation
def add_venue(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    capacity: int,
    loading_bays: int = 1,
    late_fee_cents_per_hour: int = 0,
    address: str = "",
) -> Row:
    """Register a venue; kind, capacity and bays are explicit."""
    code = v.require_code(code, "venue code")
    create_row(
        db,
        actor,
        "events_venues",
        "events_venue",
        "venue",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "kind": v.require_choice(kind, VENUE_KINDS, "venue kind"),
            "capacity": require_count(capacity, "capacity", 1),
            "loading_bays": v.require_strict_int(loading_bays, "loading bays", 1, 64),
            "late_fee_cents_per_hour": require_cents(
                late_fee_cents_per_hour, "late fee per hour", 0
            ),
            "address": v.optional_text(address, "address"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind.strip().lower()},
    )
    return get_venue(db, code)


def get_venue(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "venue")


def list_venues(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned_status = v.check_listing(limit, status, VENUE_STATUSES)
    cleaned_kind = v.require_choice(kind, VENUE_KINDS, "kind") if kind else None
    return list_rows(
        db, _SELECT, "x.code", limit, ("x.kind", cleaned_kind), ("x.status", cleaned_status)
    )


@mutation
def set_venue_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Suspend, reactivate or close a venue; closed is terminal.

    A venue with live bookings cannot close under them: the events
    are public commitments, so they must settle or cancel first.
    """
    status = v.require_choice(status, VENUE_STATUSES, "status")
    row = get_venue(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "venue", code)
    if status == "closed":
        live = db.query_one(
            f"SELECT COUNT(*) AS n FROM events_bookings WHERE venue_id = ?"  # noqa: S608
            f" AND status IN ({_LIVE})",
            (row["id"],),
        )
        if live and int(live["n"]):
            raise StateError(
                f"venue {code} has {live['n']} live booking(s); settle or cancel them first"
            )
    record_status_change(db, actor, "events_venues", "events_venue", code, row, status)
    return get_venue(db, code)


def require_active_venue(db: Database, code: str) -> Row:
    row = get_venue(db, code)
    if row["status"] != "active":
        raise StateError(f"venue {code} is {row['status']}; new bookings need an active venue")
    return row


@mutation
def add_venue_hold(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    kind: str,
    starts_at: str,
    ends_at: str,
    reason: str,
) -> Row:
    """Block a venue span; refused over any overlapping live booking."""
    code = v.require_code(code, "hold code")
    venue = get_venue(db, venue_code)
    if venue["status"] == "closed":
        raise StateError(f"venue {venue_code} is closed; holds belong on a live venue")
    start, end = require_span(starts_at, ends_at, "hold")
    clash = db.query_one(
        f"SELECT code FROM events_bookings WHERE venue_id = ?"  # noqa: S608
        f" AND status IN ({_LIVE}) AND starts_at < ? AND ? < ends_at ORDER BY starts_at",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    if clash:
        raise ConflictError(f"hold overlaps live booking {clash['code']} at venue {venue_code}")
    create_row(
        db,
        actor,
        "events_venue_holds",
        "events_venue_hold",
        "venue hold",
        {
            "code": code,
            "venue_id": venue["id"],
            "kind": v.require_choice(kind, HOLD_KINDS, "hold kind"),
            "starts_at": moment_text(start),
            "ends_at": moment_text(end),
            "reason": v.require_text(reason, "reason", 500),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "venue": venue_code},
    )
    return get_row(db, _HOLD_SELECT, code, "venue hold")


def venue_calendar(
    db: Database, venue_code: str, period_start: str, period_end: str
) -> dict[str, object]:
    """Bookings and holds touching a period, with collision flags.

    Drafts are shown but only live bookings collide: a draft is a
    pencil mark, a confirmed event is a public commitment. The
    ``has_conflicts`` flag is the CLI's negative answer.
    """
    venue = get_venue(db, venue_code)
    start, end = require_span(period_start, period_end, "period")
    bookings = db.query(
        "SELECT code, title, starts_at, ends_at, status, expected_attendance"
        " FROM events_bookings WHERE venue_id = ? AND status <> 'cancelled'"
        " AND starts_at < ? AND ? < ends_at ORDER BY starts_at, code",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    holds = db.query(
        "SELECT code, kind, starts_at, ends_at, reason FROM events_venue_holds"
        " WHERE venue_id = ? AND status = 'active'"
        " AND starts_at < ? AND ? < ends_at ORDER BY starts_at, code",
        (venue["id"], moment_text(end), moment_text(start)),
    )
    conflicts: list[dict[str, object]] = []
    live = [row for row in bookings if row["status"] in LIVE_BOOKING_STATUSES]
    for index, first in enumerate(live):
        for second in live[index + 1 :]:
            if first["starts_at"] < second["ends_at"] and second["starts_at"] < first["ends_at"]:
                conflicts.append(
                    {"kind": "booking_overlap", "a": first["code"], "b": second["code"]}
                )
        for hold in holds:
            if first["starts_at"] < hold["ends_at"] and hold["starts_at"] < first["ends_at"]:
                conflicts.append({"kind": "hold_overlap", "a": first["code"], "b": hold["code"]})
    return {
        "venue_code": venue_code,
        "venue_kind": venue["kind"],
        "capacity": venue["capacity"],
        "period_start": moment_text(start),
        "period_end": moment_text(end),
        "bookings": bookings,
        "holds": holds,
        "conflicts": conflicts,
        "has_conflicts": bool(conflicts),
    }
