"""Machines: washers, dryers, ironers and folders, and their upkeep.

A machine belongs to a plant, runs a named set of wash programs, and has a
gram capacity wash batches must respect. Maintenance is scheduled by days
and/or wash cycles -- whichever falls due first -- and downtime is recorded
as events with start, end and cost, so availability over a period is
arithmetic over records rather than someone's memory. A machine in
maintenance or retired takes no new batches.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plants import get_plant, require_active_plant
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)

MACHINE_KINDS = ("washer", "dryer", "ironer", "folder", "tunnel", "other")
MACHINE_STATUSES = ("active", "maintenance", "retired")
EVENT_KINDS = ("planned", "unplanned", "breakdown", "inspection")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}


def parse_programs(value: str) -> tuple[str, ...]:
    programs: list[str] = []
    for part in value.split(","):
        program = part.strip().lower()
        if not program:
            continue
        require_choice(program, WASH_PROGRAMS, "wash program")
        if program not in programs:
            programs.append(program)
    if not programs:
        raise ValidationError("a machine must run at least one wash program")
    return tuple(programs)


def add_machine(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    capacity_grams: int,
    programs: str = "standard",
    installed_on: str | None = None,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "machine code")
    kind = require_choice(kind, MACHINE_KINDS, "machine kind")
    require_int(capacity_grams, "capacity grams", 1, 100000000)
    program_list = parse_programs(programs)
    installed = parse_date(installed_on, "installed date") if installed_on else None
    with db.write():
        plant = require_active_plant(db, plant_code)
        if db.query_one("SELECT id FROM machines WHERE code = ?", (code,)):
            raise ConflictError(f"machine code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO machines (code, plant_id, name, kind, capacity_grams,"
            " programs, installed_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                plant["id"],
                require_text(name, "name"),
                kind,
                capacity_grams,
                ",".join(program_list),
                installed.isoformat() if installed else None,
                utc_now(),
            ),
        )
        machine_id = int(cursor.lastrowid or 0)
        db.audit(
            actor,
            "machine.add",
            "machine",
            machine_id,
            {"code": code, "plant": plant_code, "kind": kind},
        )
    return get_machine(db, code)


def get_machine(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT m.*, p.code AS plant_code FROM machines m"
        " JOIN plants p ON p.id = m.plant_id WHERE m.code = ?",
        (require_code(code, "machine code"),),
    )
    if row is None:
        raise NotFoundError(f"no such machine: {code}")
    row["program_list"] = str(row["programs"]).split(",")
    return row


def list_machines(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, MACHINE_STATUSES, "status")
    if kind is not None:
        kind = require_choice(kind, MACHINE_KINDS, "machine kind")
    return db.query(
        "SELECT m.*, p.code AS plant_code FROM machines m"
        " JOIN plants p ON p.id = m.plant_id"
        " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR m.status = ?)"
        "   AND (? IS NULL OR m.kind = ?)"
        " ORDER BY p.code, m.code LIMIT ?",
        (plant_code, plant_code, status, status, kind, kind, limit),
    )


def set_machine_status(db: Database, actor: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, MACHINE_STATUSES, "status")
    with db.write():
        machine = get_machine(db, code)
        current = str(machine["status"])
        if status == current:
            raise StateError(f"machine {code} is already {status}")
        if status not in _TRANSITIONS[current]:
            raise StateError(f"machine {code} cannot move from {current} to {status}")
        if status in ("maintenance", "retired"):
            open_batches = db.query_one(
                "SELECT COUNT(*) AS n FROM wash_batches WHERE machine_id = ?"
                " AND status NOT IN ('done', 'failed')",
                (machine["id"],),
            )
            if open_batches and int(open_batches["n"]) > 0:
                raise ConflictError(f"machine {code} has {open_batches['n']} unfinished batch(es)")
        db.execute("UPDATE machines SET status = ? WHERE id = ?", (status, machine["id"]))
        db.audit(
            actor,
            "machine.status",
            "machine",
            int(machine["id"]),
            {"from": current, "to": status},
        )
    return get_machine(db, code)


def require_machine_for_batch(db: Database, code: str, program: str, capacity_grams: int) -> Row:
    """Validate a machine can take a batch; returns the machine row."""
    machine = get_machine(db, code)
    if machine["status"] != "active":
        raise StateError(f"machine {code} is {machine['status']}; it takes no new batches")
    if program not in machine["program_list"]:
        raise ConflictError(f"machine {code} does not run {program} (runs {machine['programs']})")
    if capacity_grams > int(machine["capacity_grams"]):
        raise ConflictError(
            f"batch capacity {capacity_grams}g exceeds machine {code}"
            f" capacity {machine['capacity_grams']}g"
        )
    return machine


def record_machine_cycle(db: Database, machine_id: int) -> int:
    """Count one completed wash cycle; returns the new total."""
    db.execute("UPDATE machines SET cycle_count = cycle_count + 1 WHERE id = ?", (machine_id,))
    row = db.query_one("SELECT cycle_count FROM machines WHERE id = ?", (machine_id,))
    return int(row["cycle_count"]) if row else 0


def add_maintenance_schedule(
    db: Database,
    actor: str,
    machine_code: str,
    name: str,
    interval_days: int | None = None,
    interval_cycles: int | None = None,
    last_done_on: str | None = None,
) -> Row:
    actor = require_actor(actor)
    if interval_days is None and interval_cycles is None:
        raise ValidationError("a schedule needs an interval in days and/or cycles")
    if interval_days is not None:
        require_int(interval_days, "interval days", 1, 3650)
    if interval_cycles is not None:
        require_int(interval_cycles, "interval cycles", 1, 1000000)
    last_done = parse_date(last_done_on, "last done date") if last_done_on else None
    with db.write():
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
    actor = require_actor(actor)
    kind = require_choice(kind, EVENT_KINDS, "event kind")
    require_int(cost_cents, "cost", 0, 100000000)
    started = _parse_moment(started_at, "started at")
    ended = _parse_moment(ended_at, "ended at") if ended_at else None
    if ended is not None and ended < started:
        raise ValidationError("downtime cannot end before it starts")
    with db.write():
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
                raise NotFoundError(
                    f"machine {machine_code} has no schedule named {schedule_name!r}"
                )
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


def close_downtime(
    db: Database, actor: str, machine_code: str, ended_at: str, cost_cents: int | None = None
) -> Row:
    """Close the machine's open downtime event and return it to service."""
    actor = require_actor(actor)
    ended = _parse_moment(ended_at, "ended at")
    with db.write():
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
