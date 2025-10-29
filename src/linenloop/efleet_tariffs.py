"""Time-of-use charging tariffs.

A tariff is a window (which may wrap midnight, as night rates
do) with a price in cents per kWh and a grid carbon intensity in
grams per kWh, effective-dated. Two active tariffs may not claim
the same minute on overlapping dates, so the rate in force at a
session start is unambiguous.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    moment_out,
    require_count,
    stamp,
    window_contains,
    window_minutes,
    windows_overlap,
)
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

TARIFF_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_SELECT = "SELECT x.* FROM efleet_tariffs x"


def tariff_window(row: Row) -> tuple[int, int]:
    return (
        window_minutes(str(row["window_start"]), "window start"),
        window_minutes(str(row["window_end"]), "window end"),
    )


@mutation
def add_tariff(
    db: Database,
    actor: str,
    code: str,
    name: str,
    window_start: str,
    window_end: str,
    cents_per_kwh: int,
    carbon_g_per_kwh: int,
    effective_from: str,
    *,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "tariff code")
    start_min = window_minutes(window_start, "window start")
    end_min = window_minutes(window_end, "window end")
    if start_min == end_min:
        raise ValidationError("tariff window must not start and end at the same time")
    start, end = v.parse_period(effective_from, effective_to or effective_from)
    create_coded(
        db,
        actor,
        "efleet_tariffs",
        "efleet_tariff",
        "tariff",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "window_start": v.require_time(window_start, "window start"),
            "window_end": v.require_time(window_end, "window end"),
            "cents_per_kwh": require_count(cents_per_kwh, "cents per kwh", 0, 100000),
            "carbon_g_per_kwh": require_count(carbon_g_per_kwh, "carbon g per kwh", 0, 100000),
            "effective_from": start.isoformat(),
            "effective_to": end.isoformat() if effective_to else None,
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_tariff(db, code)


def get_tariff(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "tariff")


def list_tariffs(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, TARIFF_STATUSES)
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_tariff_status(db: Database, actor: str, code: str, status: str) -> Row:
    tariff = get_tariff(db, code)
    if status == "active":
        window = tariff_window(tariff)
        others = db.query(
            "SELECT * FROM efleet_tariffs WHERE status = 'active' AND id != ?"
            " AND effective_from <= COALESCE(?, '9999-12-31')"
            " AND COALESCE(effective_to, '9999-12-31') >= ?",
            (tariff["id"], tariff["effective_to"], tariff["effective_from"]),
        )
        for other in others:
            if windows_overlap(window, tariff_window(other)):
                raise ConflictError(f"tariff {code} window overlaps active tariff {other['code']}")
    move_status(
        db,
        actor,
        "efleet_tariffs",
        "efleet_tariff",
        "tariff",
        tariff,
        status,
        _TRANSITIONS,
    )
    return get_tariff(db, code)


def tariff_at(db: Database, at: datetime) -> Row:
    """The active tariff in force at ``at``; refused when none is."""
    day = at.date().isoformat()
    rows = db.query(
        "SELECT * FROM efleet_tariffs WHERE status = 'active'"
        " AND effective_from <= ? AND COALESCE(effective_to, '9999-12-31') >= ?"
        " ORDER BY code",
        (day, day),
    )
    minute = at.hour * 60 + at.minute
    for row in rows:
        if window_contains(*tariff_window(row), minute):
            return row
    raise ValidationError(f"no active tariff covers {moment_out(at)}")
