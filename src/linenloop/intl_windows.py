"""Timezone-aware delivery windows and exact UTC conversion.

A delivery window is stated in plant-local wall time on named
weekdays, in the timezone of the plant's assignment to that country
-- a window in a timezone the plant does not hold is refused at
creation. Converting a window on a date goes through
:mod:`zoneinfo` and states its DST handling explicitly:

* a normal local time converts with its true offset;
* an ambiguous local time (the repeated hour when clocks go back)
  opens at its first occurrence and closes at its second, so the
  window covers both;
* a nonexistent local time (the skipped hour when clocks go
  forward) maps to the transition instant itself -- the first valid
  moment after the gap -- so a window wholly inside the gap is
  empty and reported empty, never silently shifted by an hour.

Date exceptions close a window for a day or override its local
times (a public holiday, a one-off early run). Conflict detection
compares windows for one plant in UTC on a stated date, which is
where cross-timezone overlaps actually appear: two windows that
never overlap on paper can collide for one week a year when only
one of their zones has moved its clocks.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import (
    create_row,
    get_row,
    list_rows,
    require_timezone,
    stamp,
)
from linenloop.intl_countries import require_active_country
from linenloop.plants import get_plant

_SELECT = (
    "SELECT x.*, p.code AS plant_code, c.code AS country_code"
    " FROM intl_delivery_windows x"
    " JOIN plants p ON p.id = x.plant_id"
    " JOIN intl_countries c ON c.id = x.country_id"
)
EXCEPTION_KINDS = ("closed", "override")


def _minutes(hhmm: str) -> int:
    hours, _, minutes = hhmm.partition(":")
    return int(hours) * 60 + int(minutes)


def _window_times(local_start: str, local_end: str) -> tuple[str, str]:
    start = v.require_time(local_start, "local start")
    end = v.require_time(local_end, "local end")
    if _minutes(end) <= _minutes(start):
        raise ValidationError(
            "local end must be after local start; overnight windows are stated as two windows"
        )
    return start, end


@mutation
def add_window(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    country_code: str,
    weekdays: str,
    local_start: str,
    local_end: str,
    timezone_name: str,
) -> Row:
    code = v.require_code(code, "window code")
    plant = get_plant(db, plant_code)
    country = require_active_country(db, country_code)
    days = v.parse_weekdays(weekdays)
    start, end = _window_times(local_start, local_end)
    zone = require_timezone(timezone_name)
    held = db.query_one(
        "SELECT id FROM intl_plant_assignments WHERE plant_id = ?"
        " AND country_id = ? AND timezone = ? AND status = 'active'",
        (plant["id"], country["id"], zone),
    )
    if held is None:
        raise StateError(
            f"plant {plant_code} holds no active assignment in {country_code}"
            f" with timezone {zone}; the window timezone must be the plant's own"
        )
    # Same plant, same timezone, shared weekday, overlapping local
    # times is a certain collision on every such date: refuse it at
    # creation. Cross-timezone pairs are left to window-conflicts,
    # because their overlap depends on the date.
    others = db.query(
        "SELECT code, weekdays, local_start, local_end FROM intl_delivery_windows"
        " WHERE plant_id = ? AND timezone = ? AND status = 'active'",
        (plant["id"], zone),
    )
    for other in others:
        shared = set(days) & set(v.parse_weekdays(str(other["weekdays"])))
        if (
            shared
            and _minutes(start) < _minutes(str(other["local_end"]))
            and (_minutes(str(other["local_start"])) < _minutes(end))
        ):
            raise ConflictError(
                f"window {other['code']} already covers plant {plant_code}"
                f" {other['local_start']}-{other['local_end']} {zone}"
                " on a shared weekday"
            )
    create_row(
        db,
        actor,
        "intl_delivery_windows",
        "intl_window",
        "delivery window",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "country_id": int(country["id"]),
            "weekdays": v.format_weekdays(days),
            "local_start": start,
            "local_end": end,
            "timezone": zone,
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "plant": plant_code, "timezone": zone},
    )
    return get_window(db, code)


def get_window(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "delivery window")


def list_windows(db: Database, plant_code: str | None = None, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    return list_rows(db, _SELECT, "x.code", limit, ("x.plant_id", plant_id))


@mutation
def add_exception(
    db: Database,
    actor: str,
    code: str,
    window_code: str,
    on: str,
    kind: str,
    local_start: str,
    local_end: str,
    reason: str,
) -> Row:
    code = v.require_code(code, "exception code")
    window = get_window(db, window_code)
    when = v.parse_date(on, "exception date")
    cleaned = v.require_choice(kind, EXCEPTION_KINDS, "exception kind")
    if cleaned == "closed":
        if local_start.strip() or local_end.strip():
            raise ValidationError("a closed exception states no local times")
        start = end = ""
    else:
        start, end = _window_times(local_start, local_end)
    duplicate = db.query_one(
        "SELECT code FROM intl_schedule_exceptions WHERE window_id = ? AND on_date = ?",
        (window["id"], when.isoformat()),
    )
    if duplicate:
        raise ConflictError(
            f"window {window_code} already has exception {duplicate['code']} on {when}"
        )
    create_row(
        db,
        actor,
        "intl_schedule_exceptions",
        "intl_exception",
        "schedule exception",
        {
            "code": code,
            "window_id": int(window["id"]),
            "on_date": when.isoformat(),
            "kind": cleaned,
            "local_start": start,
            "local_end": end,
            "reason": v.require_text(reason, "exception reason"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "window": window_code, "on": when.isoformat()},
    )
    return get_row(
        db,
        "SELECT x.*, w.code AS window_code FROM intl_schedule_exceptions x"
        " JOIN intl_delivery_windows w ON w.id = x.window_id",
        code,
        "schedule exception",
    )
