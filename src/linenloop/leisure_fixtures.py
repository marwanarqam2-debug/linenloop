"""Fixture and event calendars: crowds that drive towel demand.

A fixture names its venue, its window and the crowd expected;
towel demand is the crowd times the towels-per-attendee rate in
basis points, rounded up exactly, because half a towel is a
towel someone waits for. Expected and actual attendance may not
pass venue capacity, and two live fixtures may not overlap at
one venue -- the calendar is the promise the laundry plans
against, so it cannot promise the same gate twice. Completing a
fixture restates demand from the actual crowd.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    ceil_div,
    moment,
    ratio_bps,
    require_bps,
    require_count,
    stamp,
)
from linenloop.leisure_venues import require_active_venue
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

FIXTURE_KINDS = ("match", "tournament", "concert", "class", "exhibition", "other")
FIXTURE_STATUSES = ("scheduled", "confirmed", "postponed", "completed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("confirmed", "postponed", "cancelled"),
    "confirmed": ("postponed", "cancelled"),
    "postponed": ("scheduled", "cancelled"),
    "completed": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, vn.code AS venue_code, vn.capacity AS venue_capacity"
    " FROM leisure_fixtures x JOIN leisure_venues vn ON vn.id = x.venue_id"
)


def demand_for(attendance: int, towels_per_attendee_bps: int) -> int:
    """Towels a crowd needs: exact ceiling of attendance x rate."""
    return ceil_div(attendance * towels_per_attendee_bps, 10000)


def _with_fill(row: Row) -> Row:
    crowd = int(row["actual_attendance"]) or int(row["expected_attendance"])
    row["fill_bps"] = ratio_bps(crowd, int(row["venue_capacity"]))
    return row


@mutation
def add_fixture(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    name: str,
    starts_at: str,
    ends_at: str,
    expected_attendance: int = 0,
    fixture_kind: str = "match",
    towels_per_attendee_bps: int = 0,
) -> Row:
    code = v.require_code(code, "fixture code")
    kind = v.require_choice(fixture_kind, FIXTURE_KINDS, "fixture kind")
    starts, starts_text = moment(starts_at, "fixture start")
    ends, ends_text = moment(ends_at, "fixture end")
    if ends <= starts:
        raise ValidationError("fixture end must be after its start")
    expected = require_count(expected_attendance, "expected attendance")
    rate = require_bps(towels_per_attendee_bps, "towels per attendee bps")
    venue = require_active_venue(db, venue_code)
    if expected > int(venue["capacity"]):
        raise ValidationError(
            f"expected attendance {expected} exceeds venue {venue_code}"
            f" capacity {venue['capacity']}"
        )
    clash = db.query_one(
        "SELECT code FROM leisure_fixtures WHERE venue_id = ?"
        " AND status IN ('scheduled', 'confirmed')"
        " AND starts_at < ? AND ends_at > ?",
        (venue["id"], ends_text, starts_text),
    )
    if clash:
        raise ConflictError(
            f"fixture {clash['code']} already occupies venue {venue_code}"
            f" across {starts_text}..{ends_text}"
        )
    create_coded(
        db,
        actor,
        "leisure_fixtures",
        "leisure_fixture",
        "fixture",
        {
            "code": code,
            "venue_id": int(venue["id"]),
            "name": v.require_text(name, "fixture name"),
            "fixture_kind": kind,
            "starts_at": starts_text,
            "ends_at": ends_text,
            "expected_attendance": expected,
            "towels_per_attendee_bps": rate,
            "demand_towels": demand_for(expected, rate),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_fixture(db, code)


def get_fixture(db: Database, code: str) -> Row:
    return _with_fill(fetch_coded_row(db, _SELECT, code, "fixture"))


def list_fixtures(
    db: Database,
    venue_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, FIXTURE_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "x.starts_at, x.code",
        limit,
        ("vn.code", venue_code or None),
        ("x.status", cleaned),
    )
    return [_with_fill(row) for row in rows]


@mutation
def set_fixture_status(db: Database, actor: str, code: str, status: str) -> Row:
    fixture = get_fixture(db, code)
    move_status(
        db,
        actor,
        "leisure_fixtures",
        "leisure_fixture",
        "fixture",
        fixture,
        status,
        _TRANSITIONS,
    )
    return get_fixture(db, code)


@mutation
def complete_fixture(db: Database, actor: str, code: str, actual_attendance: int) -> Row:
    """Close a fixture with its real crowd; demand follows reality."""
    fixture = get_fixture(db, code)
    if fixture["status"] not in ("scheduled", "confirmed"):
        raise StateError(f"fixture {code} is {fixture['status']}; only a live fixture completes")
    actual = require_count(actual_attendance, "actual attendance")
    if actual > int(fixture["venue_capacity"]):
        raise ValidationError(
            f"actual attendance {actual} exceeds venue {fixture['venue_code']}"
            f" capacity {fixture['venue_capacity']}"
        )
    move_status(
        db,
        actor,
        "leisure_fixtures",
        "leisure_fixture",
        "fixture",
        fixture,
        "completed",
        {**_TRANSITIONS, "scheduled": ("completed",), "confirmed": ("completed",)},
        extra={
            "actual_attendance": actual,
            "demand_towels": demand_for(actual, int(fixture["towels_per_attendee_bps"])),
        },
    )
    return get_fixture(db, code)


def fixture_demand(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Per-venue fixture crowds and towel demand in a period.

    Cancelled fixtures promise nothing and are excluded; every
    other fixture counts at its stored demand, which completion
    has already restated from the actual crowd.
    """
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT vn.code AS venue_code, COUNT(*) AS fixtures,"
        " COALESCE(SUM(CASE WHEN x.actual_attendance > 0"
        "   THEN x.actual_attendance ELSE x.expected_attendance END), 0)"
        "   AS attendance,"
        " COALESCE(SUM(x.demand_towels), 0) AS demand_towels,"
        " COALESCE(MAX(x.demand_towels), 0) AS peak_fixture_towels"
        " FROM leisure_fixtures x JOIN leisure_venues vn ON vn.id = x.venue_id"
        " WHERE x.status <> 'cancelled'"
        " AND substr(x.starts_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY vn.code ORDER BY demand_towels DESC, vn.code",
        (start.isoformat(), end.isoformat()),
    )
