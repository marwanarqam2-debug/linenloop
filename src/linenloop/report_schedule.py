"""Scheduled report runs: cadence arithmetic and partial-failure runs.

Times are naive UTC ISO datetimes at second precision, like every
other timestamp in the system; the hour is therefore a UTC hour and
operators who want local mornings pick accordingly. ``next_run`` is a
pure function so the calendar rules -- strictly-after semantics and
month-end clamping that is not sticky (31 Jan -> 28 Feb -> 31 Mar) --
are testable without a database.

``run_due`` deliberately is not one transaction: each schedule runs,
writes its file and records its own ``report_runs`` row independently,
so one broken definition neither blocks nor rolls back the others.
Failures are recorded with their error and the schedule still advances
to its next occurrence; a schedule that retried a permanently broken
report every minute would bury the history that explains it. Missed
occurrences are not caught up: after downtime a daily report runs
once, not once per missed day.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
from pathlib import Path

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, require_actor, utc_now
from linenloop.errors import LinenloopError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.report_builder import get_report_definition
from linenloop.report_outputs import EXTENSIONS, FORMATS, write_output
from linenloop.report_runner import run_report

CADENCES = ("daily", "weekly", "monthly")
SCHEDULE_STATUSES = ("active", "paused")


def _validate_cadence(
    cadence: str, weekday: int | None, day_of_month: int | None, hour: int
) -> tuple[str, int | None, int | None, int]:
    cadence = v.require_choice(cadence, CADENCES, "cadence")
    v.require_int(hour, "hour", 0, 23)
    if cadence == "daily":
        if weekday is not None or day_of_month is not None:
            raise ValidationError("a daily schedule takes neither weekday nor day of month")
    elif cadence == "weekly":
        if weekday is None or day_of_month is not None:
            raise ValidationError("a weekly schedule needs a weekday and no day of month")
        v.require_int(weekday, "weekday", 0, 6)
    else:
        if day_of_month is None or weekday is not None:
            raise ValidationError("a monthly schedule needs a day of month and no weekday")
        v.require_int(day_of_month, "day of month", 1, 31)
    return cadence, weekday, day_of_month, hour


def _validate_recipients(recipients: str) -> str:
    """Normalise a comma-separated recipient list; sending is external.

    The addresses are recorded for whatever mailer picks the output
    file up; this CLI has no SMTP configuration and inventing one
    inside the scheduler would be a second, hidden mail system.
    """
    cleaned = [part.strip() for part in recipients.split(",") if part.strip()]
    if len(cleaned) > 20:
        raise ValidationError("recipients must name at most 20 addresses")
    return ",".join(v.require_email(address, "recipient") for address in cleaned)


def next_run(
    cadence: str,
    weekday: int | None,
    day_of_month: int | None,
    hour: int,
    after: datetime,
) -> datetime:
    """The first occurrence strictly after ``after``.

    Monthly schedules clamp to the month's last day when the named day
    does not exist, computed fresh from ``day_of_month`` each time, so
    a 31st schedule runs 31 Jan, 28 Feb, 31 Mar rather than sticking
    at 28. Strictly-after means a run that fires exactly on time
    schedules the next occurrence, never itself again.
    """
    cadence, weekday, day_of_month, hour = _validate_cadence(cadence, weekday, day_of_month, hour)
    base = after.replace(minute=0, second=0, microsecond=0)
    if cadence == "daily":
        candidate = base.replace(hour=hour)
        return candidate if candidate > after else candidate + timedelta(days=1)
    if cadence == "weekly":
        if weekday is None:  # validated above; narrows for mypy
            raise ValidationError("weekly schedule needs a weekday")
        delta = (weekday - after.weekday()) % 7
        candidate = (base + timedelta(days=delta)).replace(hour=hour)
        return candidate if candidate > after else candidate + timedelta(days=7)
    if day_of_month is None:  # validated above; narrows for mypy
        raise ValidationError("monthly schedule needs a day of month")
    year, month = after.year, after.month
    for _ in range(2):
        last_day = calendar.monthrange(year, month)[1]
        candidate = datetime(year, month, min(day_of_month, last_day), hour)
        if candidate > after:
            return candidate
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    raise AssertionError("monthly next_run must resolve within two months")  # pragma: no cover


def _moment(value: str | None, field: str) -> datetime:
    return v.parse_moment(value, field) if value else datetime.fromisoformat(utc_now())


@mutation
def create_schedule(
    db: Database,
    actor: str,
    code: str,
    definition_code: str,
    cadence: str,
    hour: int = 6,
    weekday: int | None = None,
    day_of_month: int | None = None,
    format: str = "csv",
    recipients: str = "",
    now: str | None = None,
) -> Row:
    code = v.require_code(code, "schedule code")
    cadence, weekday, day_of_month, hour = _validate_cadence(cadence, weekday, day_of_month, hour)
    fmt = v.require_choice(format, FORMATS, "output format")
    recipients = _validate_recipients(recipients)
    definition = get_report_definition(db, definition_code)
    if definition["status"] == "retired":
        raise StateError(f"report definition {definition_code} is retired and cannot be scheduled")
    ensure_new_code(db, "report_schedules", code, "report schedule")
    moment = _moment(now, "now")
    upcoming = next_run(cadence, weekday, day_of_month, hour, moment)
    cursor = db.execute(
        "INSERT INTO report_schedules (code, definition_id, cadence, weekday,"
        " day_of_month, hour, format, recipients, status, last_run_at, next_run_at,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL, ?, ?)",
        (
            code,
            int(definition["id"]),
            cadence,
            weekday,
            day_of_month,
            hour,
            fmt,
            recipients,
            upcoming.isoformat(timespec="seconds"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "reportsched.create",
        "report_schedule",
        int(cursor.lastrowid or 0),
        {"code": code, "definition": definition_code, "cadence": cadence},
    )
    return get_schedule(db, code)


def get_schedule(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT s.*, d.code AS definition_code FROM report_schedules s"
        " JOIN report_definitions d ON d.id = s.definition_id WHERE s.code = ?",
        code,
        "report schedule",
        "schedule code",
    )


def list_schedules(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    status = v.check_listing(limit, status, SCHEDULE_STATUSES)
    return db.query(
        "SELECT s.*, d.code AS definition_code FROM report_schedules s"
        " JOIN report_definitions d ON d.id = s.definition_id"
        " WHERE (? IS NULL OR s.status = ?) ORDER BY s.next_run_at, s.code LIMIT ?",
        (status, status, limit),
    )


@mutation
def set_schedule_status(
    db: Database, actor: str, code: str, status: str, now: str | None = None
) -> Row:
    """Pause or resume; resuming recomputes the next run from now.

    Keeping a stale ``next_run_at`` across a pause would fire the
    report the moment it resumes, however long it was paused for;
    resuming is a fresh start on the cadence instead.
    """
    status = v.require_choice(status, SCHEDULE_STATUSES, "schedule status")
    schedule = get_schedule(db, code)
    if schedule["status"] == status:
        raise StateError(f"report schedule {code} is already {status}")
    upcoming = schedule["next_run_at"]
    if status == "active":
        upcoming = next_run(
            str(schedule["cadence"]),
            schedule["weekday"],
            schedule["day_of_month"],
            int(schedule["hour"]),
            _moment(now, "now"),
        ).isoformat(timespec="seconds")
    db.execute(
        "UPDATE report_schedules SET status = ?, next_run_at = ? WHERE id = ?",
        (status, upcoming, int(schedule["id"])),
    )
    db.audit(
        actor,
        "reportsched.status",
        "report_schedule",
        int(schedule["id"]),
        {"code": code, "status": status},
    )
    return get_schedule(db, code)


def due_schedules(db: Database, at: str | None = None) -> list[Row]:
    """Active schedules whose next run is at or before ``at``."""
    moment = _moment(at, "at")
    return db.query(
        "SELECT s.*, d.code AS definition_code FROM report_schedules s"
        " JOIN report_definitions d ON d.id = s.definition_id"
        " WHERE s.status = 'active' AND s.next_run_at <= ?"
        " ORDER BY s.next_run_at, s.code",
        (moment.isoformat(timespec="seconds"),),
    )


def _run_code(db: Database, schedule_code: str, moment: datetime) -> str:
    base = f"{schedule_code}-{moment:%Y%m%d%H%M%S}"
    candidate = base
    suffix = 2
    while db.query_one("SELECT id FROM report_runs WHERE code = ?", (candidate,)):
        candidate = f"{base}-{suffix}"
        suffix += 1
    return candidate


@mutation
def _record_run(
    db: Database,
    actor: str,
    schedule: Row,
    moment: datetime,
    status: str,
    rows: int,
    output_path: str,
    error: str,
    duration_ms: int,
) -> Row:
    """Record one run and advance the schedule, in one transaction."""
    code = _run_code(db, str(schedule["code"]), moment)
    cursor = db.execute(
        "INSERT INTO report_runs (code, schedule_id, definition_id, ran_at, rows,"
        " format, output_path, status, error, duration_ms)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            int(schedule["id"]),
            int(schedule["definition_id"]),
            moment.isoformat(timespec="seconds"),
            rows,
            str(schedule["format"]),
            output_path,
            status,
            error,
            duration_ms,
        ),
    )
    upcoming = next_run(
        str(schedule["cadence"]),
        schedule["weekday"],
        schedule["day_of_month"],
        int(schedule["hour"]),
        moment,
    )
    db.execute(
        "UPDATE report_schedules SET last_run_at = ?, next_run_at = ? WHERE id = ?",
        (
            moment.isoformat(timespec="seconds"),
            upcoming.isoformat(timespec="seconds"),
            int(schedule["id"]),
        ),
    )
    db.audit(
        actor,
        "reportsched.run",
        "report_run",
        int(cursor.lastrowid or 0),
        {"code": code, "schedule": schedule["code"], "status": status, "rows": rows},
    )
    return {
        "code": code,
        "schedule_code": schedule["code"],
        "definition_code": schedule["definition_code"],
        "ran_at": moment.isoformat(timespec="seconds"),
        "rows": rows,
        "format": schedule["format"],
        "output_path": output_path,
        "status": status,
        "error": error,
        "duration_ms": duration_ms,
        "next_run_at": upcoming.isoformat(timespec="seconds"),
    }


def run_schedule(
    db: Database, actor: str, code: str, at: str | None, output_dir: str | Path
) -> Row:
    """Run one schedule now, recording success or failure either way.

    A failure to produce the report (retired definition, unwritable
    directory, a definition the catalogue no longer accepts) is data
    for the run history, not an exception for the caller; only a
    failure to record that history propagates.
    """
    actor = require_actor(actor)
    schedule = get_schedule(db, code)
    moment = _moment(at, "at")
    fmt = str(schedule["format"])
    try:
        result = run_report(db, str(schedule["definition_code"]))
        filename = f"{schedule['code']}-{moment:%Y%m%dT%H%M%S}.{EXTENSIONS[fmt]}"
        written = write_output(result, fmt, Path(output_dir) / filename)
    except (LinenloopError, OSError) as exc:
        message = exc.message if isinstance(exc, LinenloopError) else str(exc)
        return _record_run(db, actor, schedule, moment, "failed", 0, "", message, 0)
    return _record_run(
        db,
        actor,
        schedule,
        moment,
        "ok",
        int(result["row_count"]),
        str(written["path"]),
        "",
        int(result["duration_ms"]),
    )


def run_due(db: Database, actor: str, at: str | None, output_dir: str | Path) -> list[Row]:
    """Run every due schedule; each succeeds or fails on its own."""
    actor = require_actor(actor)
    moment = _moment(at, "at")
    return [
        run_schedule(db, actor, str(schedule["code"]), moment.isoformat(), output_dir)
        for schedule in due_schedules(db, moment.isoformat())
    ]


def list_runs(
    db: Database,
    definition_code: str | None = None,
    schedule_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    """Run history, newest first, optionally filtered."""
    status = v.check_listing(limit, status, ("ok", "failed"))
    if definition_code is not None:
        get_report_definition(db, definition_code)
    if schedule_code is not None:
        get_schedule(db, schedule_code)
    return db.query(
        "SELECT r.*, d.code AS definition_code, s.code AS schedule_code"
        " FROM report_runs r"
        " JOIN report_definitions d ON d.id = r.definition_id"
        " LEFT JOIN report_schedules s ON s.id = r.schedule_id"
        " WHERE (? IS NULL OR d.code = ?) AND (? IS NULL OR s.code = ?)"
        " AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.id DESC LIMIT ?",
        (
            definition_code,
            definition_code,
            schedule_code,
            schedule_code,
            status,
            status,
            limit,
        ),
    )
