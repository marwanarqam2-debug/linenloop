"""Machines: washers, dryers, ironers and folders.

A machine belongs to a plant, runs a named set of wash programs, and has a
gram capacity wash batches must respect. A machine in maintenance or
retired takes no new batches. Schedules and downtime live in
:mod:`linenloop.maintenance`.
"""

from __future__ import annotations

from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.plants import require_active_plant
from linenloop.records import check_transition, ensure_new_code
from linenloop.validation import (
    parse_date,
    require_choice,
    require_code,
    require_int,
    require_text,
)

MACHINE_KINDS = ("washer", "dryer", "ironer", "folder", "tunnel", "other")
MACHINE_STATUSES = ("active", "maintenance", "retired")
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


@mutation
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
    code = require_code(code, "machine code")
    kind = require_choice(kind, MACHINE_KINDS, "machine kind")
    require_int(capacity_grams, "capacity grams", 1, 100000000)
    program_list = parse_programs(programs)
    installed = parse_date(installed_on, "installed date") if installed_on else None
    plant = require_active_plant(db, plant_code)
    ensure_new_code(db, "machines", code, "machine")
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


@mutation
def set_machine_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = require_choice(status, MACHINE_STATUSES, "status")
    machine = get_machine(db, code)
    current = str(machine["status"])
    check_transition(current, status, _TRANSITIONS, "machine", code)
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
