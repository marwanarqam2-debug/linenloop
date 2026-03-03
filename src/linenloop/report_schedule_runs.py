"""Executing due report schedules and recording runs."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, require_actor
from linenloop.errors import LinenloopError
from linenloop.report_builder import get_report_definition
from linenloop.report_outputs import EXTENSIONS, write_output
from linenloop.report_runner import run_report
from linenloop.report_schedule import due_schedules, get_schedule, moment_of, next_run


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
    moment = moment_of(at, "at")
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
    moment = moment_of(at, "at")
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
