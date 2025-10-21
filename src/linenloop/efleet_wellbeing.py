"""Driver wellbeing from route assignments.

An assignment records one driver's shift -- optionally tied to a
route and an EV by code -- with break and driving minutes.
Night minutes (22:00-06:00) are derived from the shift window,
never typed in. Compliance rules are stated constants: a shift
over ten hours, driving over four and a half hours without a
45-minute break, or more than four night hours each name a
violation on the record. The period report adds what one shift
cannot show: totals, night-shift count, longest shift, and rest
gaps under eleven hours between consecutive shifts.
"""

from __future__ import annotations

from itertools import pairwise

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    minutes_between,
    moment,
    moment_out,
    night_minutes,
    require_count,
    resolve_route_code,
    stamp,
)
from linenloop.efleet_registry import get_ev
from linenloop.errors import ValidationError
from linenloop.records import create_coded, fetch_coded_row, list_select, move_status

ASSIGNMENT_STATUSES = ("recorded", "void")
_TRANSITIONS: dict[str, tuple[str, ...]] = {"recorded": ("void",), "void": ()}
MAX_SHIFT_MINUTES = 600
MAX_DRIVING_WITHOUT_BREAK = 270
MIN_BREAK_MINUTES = 45
MAX_NIGHT_MINUTES = 240
MIN_REST_MINUTES = 660
_SELECT = "SELECT x.* FROM efleet_assignments x"


def shift_violations(
    shift_minutes: int, break_minutes: int, driving_minutes: int, night: int
) -> list[str]:
    violations = []
    if shift_minutes > MAX_SHIFT_MINUTES:
        violations.append("long_shift")
    if driving_minutes > MAX_DRIVING_WITHOUT_BREAK and break_minutes < MIN_BREAK_MINUTES:
        violations.append("break")
    if night > MAX_NIGHT_MINUTES:
        violations.append("night")
    return violations


@mutation
def record_assignment(
    db: Database,
    actor: str,
    code: str,
    driver_code: str,
    shift_start: str,
    shift_end: str,
    *,
    route_code: str = "",
    ev_code: str = "",
    break_minutes: int = 0,
    driving_minutes: int = 0,
) -> Row:
    code = v.require_code(code, "assignment code")
    driver = v.require_code(driver_code, "driver code")
    start = moment(shift_start, "shift start")
    end = moment(shift_end, "shift end")
    shift = minutes_between(start, end, "shift")
    if shift > 1440:
        raise ValidationError(f"shift of {shift} minutes exceeds one day")
    breaks = require_count(break_minutes, "break minutes", 0, 1440)
    driving = require_count(driving_minutes, "driving minutes", 0, 1440)
    if breaks + driving > shift:
        raise ValidationError(
            f"break {breaks} plus driving {driving} minutes exceeds the {shift} minute shift"
        )
    if ev_code.strip():
        get_ev(db, ev_code)
    night = night_minutes(start, end)
    violations = shift_violations(shift, breaks, driving, night)
    create_coded(
        db,
        actor,
        "efleet_assignments",
        "efleet_assignment",
        "assignment",
        {
            "code": code,
            "driver_code": driver,
            "route_code": resolve_route_code(db, route_code),
            "ev_code": ev_code.strip(),
            "shift_start": moment_out(start),
            "shift_end": moment_out(end),
            "shift_minutes": shift,
            "break_minutes": breaks,
            "driving_minutes": driving,
            "night_minutes": night,
            "violations": ",".join(violations),
            "compliant": 0 if violations else 1,
            "status": "recorded",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "assignment")


def list_assignments(
    db: Database,
    driver_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ASSIGNMENT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.shift_start, x.code",
        limit,
        ("x.driver_code", driver_code or None),
        ("x.status", cleaned),
    )


@mutation
def void_assignment(db: Database, actor: str, code: str) -> Row:
    assignment = get_assignment(db, code)
    move_status(
        db,
        actor,
        "efleet_assignments",
        "efleet_assignment",
        "assignment",
        assignment,
        "void",
        _TRANSITIONS,
    )
    return get_assignment(db, code)


def wellbeing_report(db: Database, driver_code: str, period_start: str, period_end: str) -> Row:
    """One driver's period totals, violations and rest gaps."""
    driver = v.require_code(driver_code, "driver code")
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT * FROM efleet_assignments WHERE driver_code = ?"
        " AND status = 'recorded'"
        " AND substr(shift_start, 1, 10) BETWEEN ? AND ?"
        " ORDER BY shift_start, code",
        (driver, start.isoformat(), end.isoformat()),
    )
    rest_violations = 0
    for previous, current in pairwise(rows):
        gap = (
            minutes_between(
                moment(str(previous["shift_end"]), "shift end"),
                moment(str(current["shift_start"]), "shift start"),
                "rest gap",
            )
            if str(current["shift_start"]) > str(previous["shift_end"])
            else 0
        )
        if gap < MIN_REST_MINUTES:
            rest_violations += 1
    violations = sum(1 for row in rows if not int(row["compliant"]))
    return {
        "driver_code": driver,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "assignments": len(rows),
        "shift_minutes": sum(int(row["shift_minutes"]) for row in rows),
        "break_minutes": sum(int(row["break_minutes"]) for row in rows),
        "driving_minutes": sum(int(row["driving_minutes"]) for row in rows),
        "night_minutes": sum(int(row["night_minutes"]) for row in rows),
        "night_shifts": sum(1 for row in rows if int(row["night_minutes"]) > 0),
        "longest_shift_minutes": max((int(row["shift_minutes"]) for row in rows), default=0),
        "violations": violations,
        "rest_violations": rest_violations,
        "compliant": violations == 0 and rest_violations == 0,
    }


def fleet_wellbeing(db: Database, period_start: str, period_end: str) -> Row:
    """Per-driver period aggregates in one grouped query."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT driver_code, COUNT(*) AS assignments,"
        " SUM(shift_minutes) AS shift_minutes,"
        " SUM(night_minutes) AS night_minutes,"
        " SUM(CASE WHEN night_minutes > 0 THEN 1 ELSE 0 END) AS night_shifts,"
        " SUM(CASE WHEN compliant = 0 THEN 1 ELSE 0 END) AS violations,"
        " MAX(shift_minutes) AS longest_shift_minutes"
        " FROM efleet_assignments WHERE status = 'recorded'"
        " AND substr(shift_start, 1, 10) BETWEEN ? AND ?"
        " GROUP BY driver_code ORDER BY violations DESC, driver_code",
        (start.isoformat(), end.isoformat()),
    )
    total_violations = sum(int(row["violations"]) for row in rows)
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "drivers": len(rows),
        "violations": total_violations,
        "rows": rows,
        "compliant": total_violations == 0,
    }
