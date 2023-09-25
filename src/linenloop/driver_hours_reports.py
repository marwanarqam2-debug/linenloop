"""Driver-hours compliance: violations, summaries and rest requirements."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.driver_hours import _parse_moment

MAX_DAILY_DRIVING_MINUTES = 540
MAX_DUTY_MINUTES = 780
BREAK_AFTER_DRIVING_MINUTES = 270
MIN_BREAK_MINUTES = 45
MIN_DAILY_REST_MINUTES = 660
MAX_WEEKLY_DRIVING_MINUTES = 3360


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
