"""Driver shifts and working-time compliance.

The limits are named constants, not buried numbers, because they are
policy an operator must be able to read and a regulator may change:
nine hours driving a day, thirteen hours duty, a 45-minute break
after four and a half hours driving, eleven hours daily rest, and
56 hours driving in any rolling seven days. Breaks are recorded as a
shift total, not timestamped, so the break rule is judged at shift
level -- a shift driving past the threshold without the break minutes
anywhere in it is a violation, and that approximation is stated
rather than hidden. Shifts are attributed to their start date.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.routes import get_route
from linenloop.staff import get_staff

MAX_DAILY_DRIVING_MINUTES = 540
MAX_DUTY_MINUTES = 780
BREAK_AFTER_DRIVING_MINUTES = 270
MIN_BREAK_MINUTES = 45
MIN_DAILY_REST_MINUTES = 660
MAX_WEEKLY_DRIVING_MINUTES = 3360
SHIFT_STATUSES = ("recorded", "void")


def _parse_moment(value: str, field: str) -> datetime:
    moment = v.parse_moment(value, field)
    if moment.tzinfo is not None:
        raise ValidationError(f"{field} must be a local time without an offset")
    return moment


def _overlap(db: Database, driver: str, starts: datetime, ends: datetime) -> Row | None:
    return db.query_one(
        "SELECT code, starts_at, ends_at FROM driver_shifts"
        " WHERE driver = ? AND status = 'recorded'"
        " AND starts_at < ? AND ? < ends_at ORDER BY starts_at LIMIT 1",
        (driver, ends.isoformat(timespec="minutes"), starts.isoformat(timespec="minutes")),
    )


@mutation
def record_shift(
    db: Database,
    actor: str,
    code: str,
    driver: str,
    starts_at: str,
    ends_at: str,
    break_minutes: int = 0,
    driving_minutes: int | None = None,
    other_work_minutes: int = 0,
    route_code: str | None = None,
    staff_code: str | None = None,
) -> Row:
    code = v.require_code(code, "shift code")
    driver = v.require_text(driver, "driver", 100)
    starts = _parse_moment(starts_at, "shift start")
    ends = _parse_moment(ends_at, "shift end")
    if ends <= starts:
        raise ValidationError("shift end must be after its start")
    duty = int((ends - starts).total_seconds()) // 60
    if duty > 36 * 60:
        raise ValidationError(f"shift of {duty} minutes is not one shift; split it")
    v.require_int(break_minutes, "break minutes", 0, duty)
    v.require_int(other_work_minutes, "other work minutes", 0, duty)
    if driving_minutes is None:
        # Unspecified driving is the rest of the duty: assuming the
        # driver drove is the safe direction for compliance checks.
        driving = duty - break_minutes - other_work_minutes
    else:
        driving = v.require_int(driving_minutes, "driving minutes", 0, duty)
    if break_minutes + driving + other_work_minutes > duty:
        raise ValidationError(
            f"break, driving and other work exceed the shift's {duty} duty minutes"
        )
    ensure_new_code(db, "driver_shifts", code, "driver shift")
    route_id = int(get_route(db, route_code)["id"]) if route_code else None
    if staff_code is not None:
        get_staff(db, staff_code)
    clash = _overlap(db, driver, starts, ends)
    if clash is not None:
        raise ConflictError(
            f"driver {driver} already has shift {clash['code']}"
            f" {clash['starts_at']} to {clash['ends_at']} overlapping this one"
        )
    cursor = db.execute(
        "INSERT INTO driver_shifts (code, staff_code, driver, route_id, starts_at,"
        " ends_at, break_minutes, driving_minutes, other_work_minutes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            staff_code or "",
            driver,
            route_id,
            starts.isoformat(timespec="minutes"),
            ends.isoformat(timespec="minutes"),
            break_minutes,
            driving,
            other_work_minutes,
            utc_now(),
        ),
    )
    shift_id = int(cursor.lastrowid or 0)
    db.audit(
        actor, "driver_hours.shift", "driver_shift", shift_id, {"code": code, "driver": driver}
    )
    return get_shift(db, code)


@mutation
def record_route_shift(
    db: Database,
    actor: str,
    code: str,
    route_code: str,
    starts_at: str,
    ends_at: str,
    break_minutes: int = 0,
    driving_minutes: int | None = None,
    other_work_minutes: int = 0,
) -> Row:
    """Record the shift a route's named driver worked running it."""
    route = get_route(db, route_code)
    driver = str(route["driver"]).strip()
    if not driver:
        raise StateError(f"route {route_code} names no driver; record the shift directly")
    starts = _parse_moment(starts_at, "shift start")
    if starts.date().isoformat() != str(route["scheduled_on"]):
        raise ValidationError(
            f"shift starts {starts.date()} but route {route_code} runs {route['scheduled_on']}"
        )
    # Link the staff record when the route's driver name matches one
    # exactly; ambiguous or unknown names stay name-only rather than
    # guessing which person drove.
    matches = db.query("SELECT code FROM staff WHERE name = ? AND status = 'active'", (driver,))
    staff_code = str(matches[0]["code"]) if len(matches) == 1 else None
    return record_shift(
        db,
        actor,
        code,
        driver,
        starts_at,
        ends_at,
        break_minutes,
        driving_minutes,
        other_work_minutes,
        route_code,
        staff_code,
    )


def get_shift(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT s.*, r.code AS route_code FROM driver_shifts s"
        " LEFT JOIN routes r ON r.id = s.route_id WHERE s.code = ?",
        code,
        "driver shift",
        "shift code",
    )
    starts = _parse_moment(str(row["starts_at"]), "shift start")
    ends = _parse_moment(str(row["ends_at"]), "shift end")
    row["duty_minutes"] = int((ends - starts).total_seconds()) // 60
    return row


def list_shifts(
    db: Database,
    driver: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if (period_start is None) != (period_end is None):
        raise ValidationError("a shift period needs both a start and an end")
    start = end = None
    if period_start is not None and period_end is not None:
        first, last = v.parse_period(period_start, period_end)
        start, end = first.isoformat(), last.isoformat()
    rows = list_coded(db, "driver_shifts", limit, ("driver", driver))
    result = [get_shift(db, str(row["code"])) for row in rows]
    if start is not None:
        result = [row for row in result if start <= str(row["starts_at"])[:10] <= str(end)]
    result.sort(key=lambda row: (str(row["driver"]), str(row["starts_at"])))
    return result[:limit]


@mutation
def void_shift(db: Database, actor: str, code: str, reason: str = "") -> Row:
    shift = get_shift(db, code)
    if shift["status"] != "recorded":
        raise StateError(f"shift {code} is already {shift['status']}")
    db.execute("UPDATE driver_shifts SET status = 'void' WHERE id = ?", (shift["id"],))
    db.audit(
        actor,
        "driver_hours.void",
        "driver_shift",
        int(shift["id"]),
        {"code": code, "reason": v.optional_text(reason, "reason")},
    )
    return get_shift(db, code)


def _recorded(db: Database, driver: str | None) -> list[Row]:
    rows = db.query(
        "SELECT * FROM driver_shifts WHERE status = 'recorded'"
        " AND (? IS NULL OR driver = ?) ORDER BY driver, starts_at",
        (driver, driver),
    )
    for row in rows:
        starts = _parse_moment(str(row["starts_at"]), "shift start")
        ends = _parse_moment(str(row["ends_at"]), "shift end")
        row["duty_minutes"] = int((ends - starts).total_seconds()) // 60
    return rows


def _violation(
    driver: str, rule: str, on: str, measured: int, limit: int, shift_code: str = ""
) -> dict[str, Any]:
    return {
        "driver": driver,
        "rule": rule,
        "on": on,
        "shift_code": shift_code,
        "measured_minutes": measured,
        "limit_minutes": limit,
        "excess_minutes": measured - limit if rule != "min_daily_rest" else limit - measured,
    }


def violations(
    db: Database, period_start: str, period_end: str, driver: str | None = None
) -> list[dict[str, Any]]:
    """Working-time rule breaches for shifts starting in a period.

    Rest and weekly rules look backwards beyond the period start: a
    breach on the first reported day is still a breach even when the
    shift that caused it started last period.
    """
    start, end = v.parse_period(period_start, period_end)
    shifts = _recorded(db, driver)
    found: list[dict[str, Any]] = []
    by_driver: dict[str, list[Row]] = {}
    for shift in shifts:
        by_driver.setdefault(str(shift["driver"]), []).append(shift)
    for name, rows in sorted(by_driver.items()):
        daily: dict[str, int] = {}
        for shift in rows:
            day = str(shift["starts_at"])[:10]
            daily[day] = daily.get(day, 0) + int(shift["driving_minutes"])
        for day, driving in sorted(daily.items()):
            if start.isoformat() <= day <= end.isoformat() and (
                driving > MAX_DAILY_DRIVING_MINUTES
            ):
                found.append(
                    _violation(name, "max_daily_driving", day, driving, MAX_DAILY_DRIVING_MINUTES)
                )
        previous: Row | None = None
        weekly_reported: set[str] = set()
        for shift in rows:
            day = str(shift["starts_at"])[:10]
            in_period = start.isoformat() <= day <= end.isoformat()
            if in_period and int(shift["duty_minutes"]) > MAX_DUTY_MINUTES:
                found.append(
                    _violation(
                        name,
                        "max_duty",
                        day,
                        int(shift["duty_minutes"]),
                        MAX_DUTY_MINUTES,
                        str(shift["code"]),
                    )
                )
            if (
                in_period
                and int(shift["driving_minutes"]) > BREAK_AFTER_DRIVING_MINUTES
                and int(shift["break_minutes"]) < MIN_BREAK_MINUTES
            ):
                found.append(
                    _violation(
                        name,
                        "break_after_driving",
                        day,
                        int(shift["break_minutes"]),
                        MIN_BREAK_MINUTES,
                        str(shift["code"]),
                    )
                )
            if previous is not None and in_period:
                rest = (
                    int(
                        (
                            _parse_moment(str(shift["starts_at"]), "shift start")
                            - _parse_moment(str(previous["ends_at"]), "shift end")
                        ).total_seconds()
                    )
                    // 60
                )
                if rest < MIN_DAILY_REST_MINUTES:
                    found.append(
                        _violation(
                            name,
                            "min_daily_rest",
                            day,
                            rest,
                            MIN_DAILY_REST_MINUTES,
                            str(shift["code"]),
                        )
                    )
            if in_period and day not in weekly_reported:
                window_start = (date.fromisoformat(day) - timedelta(days=6)).isoformat()
                weekly = sum(
                    int(other["driving_minutes"])
                    for other in rows
                    if window_start <= str(other["starts_at"])[:10] <= day
                )
                if weekly > MAX_WEEKLY_DRIVING_MINUTES:
                    weekly_reported.add(day)
                    found.append(
                        _violation(
                            name,
                            "max_weekly_driving",
                            day,
                            weekly,
                            MAX_WEEKLY_DRIVING_MINUTES,
                            str(shift["code"]),
                        )
                    )
            previous = shift
    found.sort(key=lambda row: (str(row["on"]), str(row["driver"]), str(row["rule"])))
    return found


def hours_summary(
    db: Database, period_start: str, period_end: str, driver: str | None = None
) -> list[dict[str, Any]]:
    """Shift, driving, duty and break totals per driver in a period."""
    start, end = v.parse_period(period_start, period_end)
    totals: dict[str, dict[str, Any]] = {}
    for shift in _recorded(db, driver):
        day = str(shift["starts_at"])[:10]
        if not start.isoformat() <= day <= end.isoformat():
            continue
        entry = totals.setdefault(
            str(shift["driver"]),
            {
                "driver": shift["driver"],
                "shifts": 0,
                "driving_minutes": 0,
                "other_work_minutes": 0,
                "break_minutes": 0,
                "duty_minutes": 0,
                "days_worked": set(),
            },
        )
        entry["shifts"] += 1
        entry["driving_minutes"] += int(shift["driving_minutes"])
        entry["other_work_minutes"] += int(shift["other_work_minutes"])
        entry["break_minutes"] += int(shift["break_minutes"])
        entry["duty_minutes"] += int(shift["duty_minutes"])
        entry["days_worked"].add(day)
    result: list[dict[str, Any]] = []
    for name in sorted(totals):
        entry = totals[name]
        result.append({**entry, "days_worked": len(entry["days_worked"])})
    return result


def rest_requirement(db: Database, driver: str, as_of: str) -> dict[str, Any]:
    """When a driver may next start, given their last recorded shift."""
    driver = v.require_text(driver, "driver", 100)
    moment = _parse_moment(as_of, "as-of moment")
    last = db.query_one(
        "SELECT code, ends_at FROM driver_shifts WHERE driver = ?"
        " AND status = 'recorded' AND ends_at <= ? ORDER BY ends_at DESC LIMIT 1",
        (driver, moment.isoformat(timespec="minutes")),
    )
    if last is None:
        return {
            "driver": driver,
            "last_shift_code": None,
            "last_ended_at": None,
            "earliest_next_start": None,
            "rest_remaining_minutes": 0,
            "may_start": True,
        }
    ended = _parse_moment(str(last["ends_at"]), "shift end")
    earliest = ended + timedelta(minutes=MIN_DAILY_REST_MINUTES)
    remaining = max(0, int((earliest - moment).total_seconds()) // 60)
    return {
        "driver": driver,
        "last_shift_code": last["code"],
        "last_ended_at": last["ends_at"],
        "earliest_next_start": earliest.isoformat(timespec="minutes"),
        "rest_remaining_minutes": remaining,
        "may_start": remaining == 0,
    }
