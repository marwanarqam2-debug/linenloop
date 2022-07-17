"""Wash planning service: calendars, schedule runs, applying a plan.

The pure scheduler in :mod:`linenloop.scheduling` decides placement; this
module gathers its inputs from the database -- queued batches as jobs,
registered machines with their shifts and blackouts, due times from the
delivery commitments clean stock is promised to -- and persists the
result as a draft schedule an operator can inspect before applying.
Applying a schedule pins each batch to its machine; it never moves stock.
"""

from __future__ import annotations

import json
from datetime import datetime, time, timedelta

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.scheduling import MachineWindow, Schedule, WashJob, schedule_jobs
from linenloop.validation import (
    parse_moment,
    require_int,
)


def _machine_windows(db: Database, plant_code: str | None) -> list[MachineWindow]:
    machines = db.query(
        "SELECT m.*, p.code AS plant_code FROM machines m"
        " JOIN plants p ON p.id = m.plant_id"
        " WHERE m.status = 'active' AND m.kind IN ('washer', 'tunnel')"
        "   AND (? IS NULL OR p.code = ?) ORDER BY m.code",
        (plant_code, plant_code),
    )
    windows: list[MachineWindow] = []
    for machine in machines:
        shifts = {
            int(row["weekday"]): (
                time.fromisoformat(str(row["start_time"])),
                time.fromisoformat(str(row["end_time"])),
            )
            for row in db.query(
                "SELECT weekday, start_time, end_time FROM machine_shifts WHERE machine_id = ?",
                (machine["id"],),
            )
        }
        blackouts = tuple(
            (
                datetime.fromisoformat(str(row["starts_at"])),
                datetime.fromisoformat(str(row["ends_at"])),
            )
            for row in db.query(
                "SELECT starts_at, ends_at FROM machine_blackouts WHERE machine_id = ?",
                (machine["id"],),
            )
        )
        windows.append(
            MachineWindow(
                code=str(machine["code"]),
                programs=tuple(str(machine["programs"]).split(",")),
                capacity_grams=int(machine["capacity_grams"]),
                shifts=shifts,
                blackouts=blackouts,
                plant_code=str(machine["plant_code"]),
            )
        )
    return windows


def _queued_jobs(db: Database, plant_code: str | None, horizon_start: datetime) -> list[WashJob]:
    batches = db.query(
        "SELECT b.id, b.code, b.program, p.code AS plant_code,"
        " COALESCE(SUM(wl.quantity * i.weight_grams), 0) AS load_grams,"
        " COALESCE(SUM(wl.quantity), 0) AS pieces"
        " FROM wash_batches b LEFT JOIN plants p ON p.id = b.plant_id"
        " LEFT JOIN wash_lines wl ON wl.batch_id = b.id"
        " LEFT JOIN items i ON i.id = wl.item_id"
        " WHERE b.status = 'queued' AND (? IS NULL OR p.code = ? OR b.plant_id IS NULL)"
        " GROUP BY b.id ORDER BY b.id",
        (plant_code, plant_code),
    )
    jobs: list[WashJob] = []
    for batch in batches:
        if int(batch["pieces"]) == 0:
            continue  # an empty batch is not work; advance_batch refuses it too
        # Due when the next delivery commitment needs this batch's items:
        # earliest planned/picked delivery from the horizon date carrying
        # any of them, else a day after the horizon opens.
        due_row = db.query_one(
            "SELECT MIN(d.scheduled_on) AS due_on FROM deliveries d"
            " JOIN delivery_lines dl ON dl.delivery_id = d.id AND dl.kind = 'deliver'"
            " WHERE d.status IN ('planned', 'picked') AND d.scheduled_on >= ?"
            "   AND dl.item_id IN (SELECT item_id FROM wash_lines WHERE batch_id = ?)",
            (horizon_start.date().isoformat(), batch["id"]),
        )
        if due_row and due_row["due_on"]:
            due_at = datetime.fromisoformat(str(due_row["due_on"])) + timedelta(hours=6)
        else:
            due_at = horizon_start + timedelta(days=1)
        jobs.append(
            WashJob(
                code=str(batch["code"]),
                program=str(batch["program"]),
                load_grams=int(batch["load_grams"]),
                due_at=due_at,
                pieces=int(batch["pieces"]),
                plant_code=batch["plant_code"] or plant_code,
            )
        )
    return jobs


def preview_schedule(
    db: Database,
    horizon_start: str,
    horizon_end: str,
    plant_code: str | None = None,
) -> Schedule:
    """Compute a schedule without persisting it."""
    start = parse_moment(horizon_start, "horizon start")
    end = parse_moment(horizon_end, "horizon end")
    if plant_code is not None:
        get_plant(db, plant_code)
    return schedule_jobs(
        _queued_jobs(db, plant_code, start),
        _machine_windows(db, plant_code),
        start,
        end,
    )


@mutation
def create_schedule(
    db: Database,
    actor: str,
    code: str,
    horizon_start: str,
    horizon_end: str,
    plant_code: str | None = None,
) -> Row:
    """Compute and persist a draft schedule for queued batches."""
    start = parse_moment(horizon_start, "horizon start")
    end = parse_moment(horizon_end, "horizon end")
    ensure_new_code(db, "wash_schedules", code, "schedule")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    result = schedule_jobs(
        _queued_jobs(db, plant_code, start),
        _machine_windows(db, plant_code),
        start,
        end,
    )
    cursor = db.execute(
        "INSERT INTO wash_schedules (code, plant_id, horizon_start, horizon_end,"
        " unscheduled, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            start.isoformat(timespec="minutes"),
            end.isoformat(timespec="minutes"),
            json.dumps(
                [{"job": u.job_code, "reason": u.reason} for u in result.unscheduled],
                sort_keys=True,
            ),
            utc_now(),
        ),
    )
    schedule_id = int(cursor.lastrowid or 0)
    for assignment in result.assignments:
        batch = db.query_one("SELECT id FROM wash_batches WHERE code = ?", (assignment.job_code,))
        machine = get_machine(db, assignment.machine_code)
        if batch is None:  # pragma: no cover - job came from the table
            raise StateError(f"batch {assignment.job_code} vanished during scheduling")
        db.execute(
            "INSERT INTO wash_schedule_assignments (schedule_id, batch_id, machine_id,"
            " starts_at, ends_at, changeover_minutes, due_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                schedule_id,
                batch["id"],
                machine["id"],
                assignment.starts_at.isoformat(timespec="minutes"),
                assignment.ends_at.isoformat(timespec="minutes"),
                assignment.changeover_minutes,
                assignment.due_at.isoformat(timespec="minutes"),
            ),
        )
    db.audit(
        actor,
        "schedule.create",
        "wash_schedule",
        schedule_id,
        {
            "code": code,
            "assigned": len(result.assignments),
            "unscheduled": len(result.unscheduled),
            "late": len(result.late_jobs),
        },
    )
    return get_schedule(db, code)


def get_schedule(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT s.*, p.code AS plant_code,"
        " COUNT(a.batch_id) AS assigned_batches"
        " FROM wash_schedules s LEFT JOIN plants p ON p.id = s.plant_id"
        " LEFT JOIN wash_schedule_assignments a ON a.schedule_id = s.id"
        " WHERE s.code = ? GROUP BY s.id",
        code,
        "schedule",
        "schedule code",
    )
    row["unscheduled_jobs"] = json.loads(str(row.pop("unscheduled")))
    return row


def list_schedules(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT s.*, p.code AS plant_code, COUNT(a.batch_id) AS assigned_batches"
        " FROM wash_schedules s LEFT JOIN plants p ON p.id = s.plant_id"
        " LEFT JOIN wash_schedule_assignments a ON a.schedule_id = s.id"
        " WHERE (? IS NULL OR s.status = ?) GROUP BY s.id ORDER BY s.id DESC LIMIT ?",
        (status, status, limit),
    )
    for row in rows:
        row["unscheduled_jobs"] = json.loads(str(row.pop("unscheduled")))
    return rows


def list_assignments(db: Database, code: str) -> list[Row]:
    schedule = get_schedule(db, code)
    rows = db.query(
        "SELECT b.code AS batch_code, b.program, m.code AS machine_code,"
        " a.starts_at, a.ends_at, a.changeover_minutes, a.due_at"
        " FROM wash_schedule_assignments a"
        " JOIN wash_batches b ON b.id = a.batch_id"
        " JOIN machines m ON m.id = a.machine_id"
        " WHERE a.schedule_id = ? ORDER BY m.code, a.starts_at",
        (schedule["id"],),
    )
    for row in rows:
        ends = datetime.fromisoformat(str(row["ends_at"]))
        due = datetime.fromisoformat(str(row["due_at"]))
        row["late_minutes"] = max(0, int((ends - due).total_seconds() // 60))
    return rows


@mutation
def apply_schedule(db: Database, actor: str, code: str) -> Row:
    """Pin each assigned batch to its machine and plant."""
    schedule = get_schedule(db, code)
    if schedule["status"] != "draft":
        raise StateError(f"schedule {code} is {schedule['status']}, not draft")
    assignments = db.query(
        "SELECT a.batch_id, a.machine_id, m.code AS machine_code, m.plant_id,"
        " b.code AS batch_code, b.status AS batch_status"
        " FROM wash_schedule_assignments a"
        " JOIN machines m ON m.id = a.machine_id"
        " JOIN wash_batches b ON b.id = a.batch_id WHERE a.schedule_id = ?",
        (schedule["id"],),
    )
    for assignment in assignments:
        if assignment["batch_status"] != "queued":
            raise ConflictError(
                f"batch {assignment['batch_code']} is {assignment['batch_status']};"
                " re-plan the schedule"
            )
        db.execute(
            "UPDATE wash_batches SET machine_id = ?, machine = ?,"
            " plant_id = COALESCE(plant_id, ?) WHERE id = ?",
            (
                assignment["machine_id"],
                assignment["machine_code"],
                assignment["plant_id"],
                assignment["batch_id"],
            ),
        )
    db.execute("UPDATE wash_schedules SET status = 'applied' WHERE id = ?", (schedule["id"],))
    db.audit(
        actor,
        "schedule.apply",
        "wash_schedule",
        int(schedule["id"]),
        {"code": code, "batches": len(assignments)},
    )
    return get_schedule(db, code)


# Calendars live in their own module; re-exported for existing callers.
from linenloop.machine_calendar import (  # noqa: E402
    add_machine_blackout,
    list_machine_blackouts,
    list_machine_shifts,
    set_machine_shift,
)

__all__ = [
    "add_machine_blackout",
    "apply_schedule",
    "create_schedule",
    "get_schedule",
    "list_assignments",
    "list_machine_blackouts",
    "list_machine_shifts",
    "list_schedules",
    "preview_schedule",
    "set_machine_shift",
]
