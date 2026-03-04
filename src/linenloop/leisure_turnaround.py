"""Matchday laundry turnaround: kits out, kits back, on the clock.

A job collects soiled kit and towels from a venue -- usually
against the fixture that dirtied them, never before that
fixture ended and never at a different venue -- and promises
them back by a due moment. It moves collected to washing to
ready to delivered; delivery stamps the turnaround in whole
minutes, the lateness past the promise, and a penalty of so
many basis points of job value per late hour or part hour,
capped at the whole value. The report is the service level:
jobs, on-time share, average turnaround and penalties owed.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.leisure_common import (
    BPS_WHOLE,
    bps_share,
    ceil_div,
    moment,
    ratio_bps,
    require_bps,
    require_cents,
    require_count,
    round_div,
    stamp,
)
from linenloop.leisure_fixtures import get_fixture
from linenloop.leisure_venues import require_active_venue
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

JOB_STATUSES = ("collected", "washing", "ready", "delivered", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "collected": ("washing", "cancelled"),
    "washing": ("ready", "cancelled"),
    "ready": ("delivered",),
    "delivered": (),
    "cancelled": (),
}

_SELECT = (
    "SELECT x.*, vn.code AS venue_code, fx.code AS fixture_code"
    " FROM leisure_turnaround_jobs x"
    " JOIN leisure_venues vn ON vn.id = x.venue_id"
    " LEFT JOIN leisure_fixtures fx ON fx.id = x.fixture_id"
)


@mutation
def add_job(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    collected_at: str,
    due_at: str,
    fixture_code: str = "",
    pieces: int = 0,
    weight_grams: int = 0,
    value_cents: int = 0,
    penalty_bps_per_hour: int = 0,
) -> Row:
    code = v.require_code(code, "turnaround job code")
    collected, collected_text = moment(collected_at, "collection moment")
    due, due_text = moment(due_at, "due moment")
    if due <= collected:
        raise ValidationError("turnaround due moment must be after collection")
    venue = require_active_venue(db, venue_code)
    fixture_id: int | None = None
    if fixture_code:
        fixture = get_fixture(db, fixture_code)
        if int(fixture["venue_id"]) != int(venue["id"]):
            raise ValidationError(
                f"fixture {fixture_code} is at venue {fixture['venue_code']}, not {venue_code}"
            )
        if fixture["status"] == "cancelled":
            raise StateError(f"fixture {fixture_code} is cancelled; it dirties no kit")
        if collected_text < str(fixture["ends_at"]):
            raise ValidationError(
                f"collection {collected_text} precedes fixture {fixture_code}"
                f" end {fixture['ends_at']}"
            )
        fixture_id = int(fixture["id"])
    create_coded(
        db,
        actor,
        "leisure_turnaround_jobs",
        "leisure_turnaround_job",
        "turnaround job",
        {
            "code": code,
            "venue_id": int(venue["id"]),
            "fixture_id": fixture_id,
            "collected_at": collected_text,
            "due_at": due_text,
            "pieces": require_count(pieces, "pieces"),
            "weight_grams": require_count(weight_grams, "weight grams", 0, 10_000_000),
            "value_cents": require_cents(value_cents, "job value cents"),
            "penalty_bps_per_hour": require_bps(penalty_bps_per_hour, "penalty bps per hour"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_job(db, code)


def get_job(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "turnaround job")
    collected, _ = moment(str(row["collected_at"]), "collection moment")
    due, _ = moment(str(row["due_at"]), "due moment")
    row["promised_minutes"] = int((due - collected).total_seconds()) // 60
    row["late"] = int(row["late_minutes"]) > 0
    return row


def list_jobs(
    db: Database,
    venue_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, JOB_STATUSES)
    rows = list_select(
        db,
        _SELECT,
        "x.due_at, x.code",
        limit,
        ("vn.code", venue_code or None),
        ("x.status", cleaned),
    )
    for row in rows:
        row["late"] = int(row["late_minutes"]) > 0
    return rows


@mutation
def move_job(
    db: Database,
    actor: str,
    code: str,
    status: str,
    returned_at: str = "",
) -> Row:
    """Advance a job; delivery needs its return moment and prices lateness."""
    job = get_job(db, code)
    target = v.require_choice(status, JOB_STATUSES, "status")
    if target != "delivered":
        if returned_at:
            raise ValidationError("--returned-at belongs to delivery, not an earlier move")
        move_status(
            db,
            actor,
            "leisure_turnaround_jobs",
            "leisure_turnaround_job",
            "turnaround job",
            job,
            target,
            _TRANSITIONS,
        )
        return get_job(db, code)
    if not returned_at:
        raise ValidationError("delivery needs --returned-at, the moment kits came back")
    returned, returned_text = moment(returned_at, "return moment")
    collected, _ = moment(str(job["collected_at"]), "collection moment")
    due, _ = moment(str(job["due_at"]), "due moment")
    if returned < collected:
        raise ValidationError("return moment precedes collection")
    turnaround = int((returned - collected).total_seconds()) // 60
    late = max(0, int((returned - due).total_seconds()) // 60)
    late_hours = ceil_div(late, 60) if late else 0
    penalty_bps = min(BPS_WHOLE, late_hours * int(job["penalty_bps_per_hour"]))
    penalty = bps_share(int(job["value_cents"]), penalty_bps)
    move_status(
        db,
        actor,
        "leisure_turnaround_jobs",
        "leisure_turnaround_job",
        "turnaround job",
        job,
        target,
        _TRANSITIONS,
        extra={
            "returned_at": returned_text,
            "turnaround_minutes": turnaround,
            "late_minutes": late,
            "penalty_cents": penalty,
        },
    )
    if penalty:
        audit_row(
            db,
            actor,
            "leisure_turnaround_job.penalty",
            "leisure_turnaround_job",
            int(job["id"]),
            {"code": code, "late_minutes": late, "penalty_cents": penalty},
        )
    return get_job(db, code)


def turnaround_report(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Per-venue service level for jobs collected in a period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT vn.code AS venue_code, COUNT(*) AS jobs,"
        " COALESCE(SUM(CASE WHEN x.status = 'delivered' THEN 1 ELSE 0 END), 0)"
        "   AS delivered,"
        " COALESCE(SUM(CASE WHEN x.status = 'delivered'"
        "   AND x.late_minutes = 0 THEN 1 ELSE 0 END), 0) AS on_time,"
        " COALESCE(SUM(CASE WHEN x.status = 'delivered'"
        "   THEN x.turnaround_minutes ELSE 0 END), 0) AS turnaround_total,"
        " COALESCE(SUM(x.pieces), 0) AS pieces,"
        " COALESCE(SUM(x.penalty_cents), 0) AS penalty_cents"
        " FROM leisure_turnaround_jobs x"
        " JOIN leisure_venues vn ON vn.id = x.venue_id"
        " WHERE x.status <> 'cancelled'"
        " AND substr(x.collected_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY vn.code ORDER BY vn.code",
        (start.isoformat(), end.isoformat()),
    )
    for row in rows:
        delivered = int(row["delivered"])
        row["on_time_bps"] = ratio_bps(int(row["on_time"]), delivered)
        row["average_turnaround_minutes"] = (
            round_div(int(row["turnaround_total"]), delivered) if delivered else 0
        )
        del row["turnaround_total"]
    return rows
