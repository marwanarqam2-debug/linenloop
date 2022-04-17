"""Maintenance schedules and downtime for registered machines.

Maintenance is scheduled by days and/or wash cycles -- whichever falls
due first -- and downtime is recorded as events with start, end and
cost, so availability over a period is arithmetic over records rather
than someone's memory.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_int,
    require_text,
)

EVENT_KINDS = ("planned", "unplanned", "breakdown", "inspection")


@mutation
def add_maintenance_schedule(
    db: Database,
    actor: str,
    machine_code: str,
    name: str,
    interval_days: int | None = None,
    interval_cycles: int | None = None,
    last_done_on: str | None = None,
) -> Row:
    if interval_days is None and interval_cycles is None:
        raise ValidationError("a schedule needs an interval in days and/or cycles")
    if interval_days is not None:
        require_int(interval_days, "interval days", 1, 3650)
    if interval_cycles is not None:
        require_int(interval_cycles, "interval cycles", 1, 1000000)
    last_done = parse_date(last_done_on, "last done date") if last_done_on else None
    machine = get_machine(db, machine_code)
    if machine["status"] == "retired":
        raise StateError(f"machine {machine_code} is retired")
    name = require_text(name, "schedule name", 100)
    if db.query_one(
        "SELECT id FROM maintenance_schedules WHERE machine_id = ? AND name = ?",
        (machine["id"], name),
    ):
        raise ConflictError(f"machine {machine_code} already has a schedule named {name!r}")
    next_due = (
        (last_done + timedelta(days=interval_days)).isoformat()
        if last_done is not None and interval_days is not None
        else None
    )
    cursor = db.execute(
        "INSERT INTO maintenance_schedules (machine_id, name, interval_days,"
        " interval_cycles, last_done_on, last_cycle_count, next_due_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            machine["id"],
            name,
            interval_days,
            interval_cycles,
            last_done.isoformat() if last_done else None,
            int(machine["cycle_count"]) if last_done else None,
            next_due,
            utc_now(),
        ),
    )
    schedule_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "machine.schedule",
        "machine",
        int(machine["id"]),
        {"schedule": name, "interval_days": interval_days, "interval_cycles": interval_cycles},
    )
    row = db.query_one("SELECT * FROM maintenance_schedules WHERE id = ?", (schedule_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("record vanished after insert")
    row["machine_code"] = machine_code
    return row


def list_maintenance_schedules(db: Database, machine_code: str) -> list[Row]:
    machine = get_machine(db, machine_code)
    rows = db.query(
        "SELECT * FROM maintenance_schedules WHERE machine_id = ? ORDER BY name",
        (machine["id"],),
    )
    for row in rows:
        row["machine_code"] = machine_code
        row["cycles_since_done"] = (
            int(machine["cycle_count"]) - int(row["last_cycle_count"])
            if row["last_cycle_count"] is not None
            else None
        )
    return rows


def due_maintenance(db: Database, as_of: str, plant_code: str | None = None) -> list[Row]:
    """Schedules due by date or by cycles, most overdue first."""
    day = parse_date(as_of, "as-of date")
    if plant_code is not None:
        get_plant(db, plant_code)
    rows = db.query(
        "SELECT s.*, m.code AS machine_code, p.code AS plant_code,"
        " m.cycle_count AS machine_cycles"
        " FROM maintenance_schedules s JOIN machines m ON m.id = s.machine_id"
        " JOIN plants p ON p.id = m.plant_id"
        " WHERE m.status != 'retired' AND (? IS NULL OR p.code = ?)"
        " ORDER BY m.code, s.name",
        (plant_code, plant_code),
    )
    due: list[Row] = []
    for row in rows:
        reasons: list[str] = []
        if row["next_due_on"] and str(row["next_due_on"]) <= day.isoformat():
            reasons.append(f"due {row['next_due_on']}")
        if row["last_done_on"] is None and row["interval_days"] is not None:
            reasons.append("never done")
        if row["interval_cycles"] is not None:
            since = int(row["machine_cycles"]) - int(row["last_cycle_count"] or 0)
            if since >= int(row["interval_cycles"]):
                reasons.append(f"{since} cycles since done (interval {row['interval_cycles']})")
            row["cycles_since_done"] = since
        if reasons:
            row["due_reason"] = "; ".join(reasons)
            due.append(row)
    due.sort(key=lambda r: (str(r["next_due_on"] or "9999"), str(r["machine_code"])))
    return due


def _parse_moment(value: str, field: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO datetime (YYYY-MM-DDTHH:MM): {value!r}"
        ) from None
    return moment


@mutation
def record_downtime(
    db: Database,
    actor: str,
    machine_code: str,
    kind: str,
    started_at: str,
    ended_at: str | None = None,
    cost_cents: int = 0,
    schedule_name: str | None = None,
    notes: str = "",
) -> Row:
    """Record a maintenance/downtime event, open-ended if still running.

    Naming a schedule marks that schedule done at the event end (or start
    when still open) and rolls its next due date and cycle baseline.
    """
    kind = require_choice(kind, EVENT_KINDS, "event kind")
    require_int(cost_cents, "cost", 0, 100000000)
    started = _parse_moment(started_at, "started at")
    ended = _parse_moment(ended_at, "ended at") if ended_at else None
    if ended is not None and ended < started:
        raise ValidationError("downtime cannot end before it starts")
    machine = get_machine(db, machine_code)
    overlap = db.query_one(
        "SELECT id FROM maintenance_events WHERE machine_id = ?"
        " AND started_at < ? AND (ended_at IS NULL OR ended_at > ?)",
        (
            machine["id"],
            (ended or started).isoformat(timespec="minutes"),
            started.isoformat(timespec="minutes"),
        ),
    )
    if overlap and ended is not None:
        raise ConflictError(f"machine {machine_code} already has downtime in that window")
    schedule_id: int | None = None
    if schedule_name:
        schedule = db.query_one(
            "SELECT * FROM maintenance_schedules WHERE machine_id = ? AND name = ?",
            (machine["id"], schedule_name),
        )
        if schedule is None:
            raise NotFoundError(f"machine {machine_code} has no schedule named {schedule_name!r}")
        schedule_id = int(schedule["id"])
        done_on: date = (ended or started).date()
        next_due = (
            (done_on + timedelta(days=int(schedule["interval_days"]))).isoformat()
            if schedule["interval_days"] is not None
            else None
        )
        db.execute(
            "UPDATE maintenance_schedules SET last_done_on = ?,"
            " last_cycle_count = ?, next_due_on = ? WHERE id = ?",
            (done_on.isoformat(), machine["cycle_count"], next_due, schedule_id),
        )
    minutes = int((ended - started).total_seconds() // 60) if ended else None
    cursor = db.execute(
        "INSERT INTO maintenance_events (machine_id, schedule_id, kind,"
        " started_at, ended_at, downtime_minutes, cost_cents, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            machine["id"],
            schedule_id,
            kind,
            started.isoformat(timespec="minutes"),
            ended.isoformat(timespec="minutes") if ended else None,
            minutes,
            cost_cents,
            optional_text(notes, "notes"),
            actor,
            utc_now(),
        ),
    )
    event_id = int(cursor.lastrowid or 0)
    if ended is None and machine["status"] == "active":
        db.execute("UPDATE machines SET status = 'maintenance' WHERE id = ?", (machine["id"],))
    db.audit(
        actor,
        "machine.downtime",
        "machine",
        int(machine["id"]),
        {"kind": kind, "minutes": minutes, "cost_cents": cost_cents},
    )
    row = db.query_one("SELECT * FROM maintenance_events WHERE id = ?", (event_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("record vanished after insert")
    row["machine_code"] = machine_code
    return row


@mutation
def close_downtime(
    db: Database, actor: str, machine_code: str, ended_at: str, cost_cents: int | None = None
) -> Row:
    """Close the machine's open downtime event and return it to service."""
    ended = _parse_moment(ended_at, "ended at")
    machine = get_machine(db, machine_code)
    event = db.query_one(
        "SELECT * FROM maintenance_events WHERE machine_id = ? AND ended_at IS NULL"
        " ORDER BY id DESC LIMIT 1",
        (machine["id"],),
    )
    if event is None:
        raise StateError(f"machine {machine_code} has no open downtime")
    started = _parse_moment(str(event["started_at"]), "started at")
    if ended < started:
        raise ValidationError("downtime cannot end before it starts")
    minutes = int((ended - started).total_seconds() // 60)
    new_cost = int(event["cost_cents"]) if cost_cents is None else cost_cents
    require_int(new_cost, "cost", 0, 100000000)
    db.execute(
        "UPDATE maintenance_events SET ended_at = ?, downtime_minutes = ?,"
        " cost_cents = ? WHERE id = ?",
        (ended.isoformat(timespec="minutes"), minutes, new_cost, event["id"]),
    )
    if machine["status"] == "maintenance":
        db.execute("UPDATE machines SET status = 'active' WHERE id = ?", (machine["id"],))
    db.audit(
        actor,
        "machine.downtime_close",
        "machine",
        int(machine["id"]),
        {"minutes": minutes},
    )
    row = db.query_one("SELECT * FROM maintenance_events WHERE id = ?", (event["id"],))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("record vanished after insert")
    row["machine_code"] = machine_code
    return row


def list_downtime(db: Database, machine_code: str | None = None, limit: int = 500) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT e.*, m.code AS machine_code, s.name AS schedule_name"
        " FROM maintenance_events e JOIN machines m ON m.id = e.machine_id"
        " LEFT JOIN maintenance_schedules s ON s.id = e.schedule_id"
        " WHERE (? IS NULL OR m.code = ?) ORDER BY e.started_at DESC, e.id DESC LIMIT ?",
        (machine_code, machine_code, limit),
    )


def downtime_summary(
    db: Database, period_start: str, period_end: str, plant_code: str | None = None
) -> list[Row]:
    """Downtime minutes, events and cost per machine over a period.

    Availability is downtime against the period's minutes; open events
    count only their closed minutes here and are flagged separately, so
    the number never pretends an ongoing outage has ended.
    """
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    if plant_code is not None:
        get_plant(db, plant_code)
    period_minutes = ((end - start).days + 1) * 24 * 60
    rows = db.query(
        "SELECT m.code AS machine_code, p.code AS plant_code, m.status,"
        " COUNT(e.id) AS events,"
        " COALESCE(SUM(e.downtime_minutes), 0) AS downtime_minutes,"
        " COALESCE(SUM(e.cost_cents), 0) AS cost_cents,"
        " COALESCE(SUM(CASE WHEN e.id IS NOT NULL AND e.ended_at IS NULL"
        "   THEN 1 ELSE 0 END), 0) AS open_events"
        " FROM machines m JOIN plants p ON p.id = m.plant_id"
        " LEFT JOIN maintenance_events e ON e.machine_id = m.id"
        "   AND date(e.started_at) BETWEEN ? AND ?"
        " WHERE (? IS NULL OR p.code = ?)"
        " GROUP BY m.id ORDER BY p.code, m.code",
        (start.isoformat(), end.isoformat(), plant_code, plant_code),
    )
    for row in rows:
        down = int(row["downtime_minutes"])
        row["period_minutes"] = period_minutes
        row["availability_bps"] = max(0, (period_minutes - down) * 10000 // period_minutes)
    return rows
