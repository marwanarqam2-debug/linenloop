"""Sequence plans: stored changeover rules and persisted optimisations.

The optimiser in :mod:`linenloop.batch_sequencing` is pure; this
module feeds it the plant's stored changeover matrix (plant rules
override all-plants rules, which override the default matrix) and
persists the chosen order next to the FIFO totals it beat, so the
saving claimed at planning time can be audited later. Applying a
plan pins named wash batches to the plan's machine; it never moves
stock or starts a wash -- dispatch stays with the washroom.
"""

from __future__ import annotations

from collections.abc import Sequence

from linenloop import changeover_rules
from linenloop import validation as v
from linenloop.batch_sequencing import (
    Matrix,
    SeqJob,
    State,
    optimise,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.machines import get_machine
from linenloop.plant_sim import DEFAULT_CYCLE_MINUTES
from linenloop.plants import get_plant
from linenloop.production_common import SOIL_CLASSES
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

PLAN_STATUSES = ("draft", "applied", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("applied", "cancelled"),
    "applied": ("cancelled",),
    "cancelled": (),
}
_SELECT = (
    "SELECT s.*, p.code AS plant_code, m.code AS machine_code"
    " FROM sequence_plans s LEFT JOIN plants p ON p.id = s.plant_id"
    " LEFT JOIN machines m ON m.id = s.machine_id"
)


def _persist_plan(
    db: Database,
    actor: str,
    code: str,
    plant_id: int | None,
    machine_id: int | None,
    jobs: Sequence[SeqJob],
    matrix: Matrix,
    start_state: State | None,
    tardiness_weight: int,
) -> Row:
    result = optimise(jobs, matrix, start_state, tardiness_weight)
    fifo = result["fifo"]
    cursor = db.execute(
        "INSERT INTO sequence_plans (code, plant_id, machine_id, method, start_program,"
        " start_soil, tardiness_weight, job_count, fifo_makespan_minutes,"
        " fifo_changeover_minutes, fifo_objective_minutes, makespan_minutes,"
        " changeover_minutes, processing_minutes, idle_minutes, tardiness_minutes,"
        " late_jobs, objective_minutes, saving_minutes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            machine_id,
            result["method"],
            start_state[0] if start_state else "",
            start_state[1] if start_state else "",
            tardiness_weight,
            len(jobs),
            fifo["makespan_minutes"],
            fifo["changeover_minutes"],
            fifo["objective_minutes"],
            result["makespan_minutes"],
            result["changeover_minutes"],
            result["processing_minutes"],
            result["idle_minutes"],
            result["tardiness_minutes"],
            result["late_jobs"],
            result["objective_minutes"],
            result["saving_minutes"],
            actor,
            utc_now(),
        ),
    )
    plan_id = int(cursor.lastrowid or 0)
    for line in result["lines"]:
        db.execute(
            "INSERT INTO sequence_plan_lines (plan_id, position, batch_code, program,"
            " soil_class, processing_minutes, setup_minutes, start_offset_minutes,"
            " finish_offset_minutes, due_offset_minutes, tardiness_minutes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_id,
                line["position"],
                line["batch_code"],
                line["program"],
                line["soil_class"],
                line["processing_minutes"],
                line["setup_minutes"],
                line["start_offset_minutes"],
                line["finish_offset_minutes"],
                line["due_offset_minutes"],
                line["tardiness_minutes"],
            ),
        )
    db.audit(
        actor,
        "sequence.plan_create",
        "sequence_plan",
        plan_id,
        {
            "code": code,
            "jobs": len(jobs),
            "method": result["method"],
            "saving_minutes": result["saving_minutes"],
        },
    )
    plan = get_plan(db, code)
    plan["improvement_bps"] = result["improvement_bps"]
    plan["changeover_saving_minutes"] = result["changeover_saving_minutes"]
    return plan


@mutation
def create_plan(
    db: Database,
    actor: str,
    code: str,
    jobs: Sequence[SeqJob],
    plant_code: str | None = None,
    machine_code: str | None = None,
    start_state: State | None = None,
    tardiness_weight: int = 1,
) -> Row:
    """Optimise an explicit job list (given in FIFO order) and persist it."""
    code = v.require_code(code, "plan code")
    v.require_int(tardiness_weight, "tardiness weight", 0, 1000)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    machine_id: int | None = None
    if machine_code:
        machine = get_machine(db, machine_code)
        if machine["status"] != "active":
            raise StateError(f"machine {machine_code} is {machine['status']}")
        if plant_id is not None and int(machine["plant_id"]) != plant_id:
            raise ConflictError(f"machine {machine_code} is not at plant {plant_code}")
        machine_id = int(machine["id"])
        if plant_id is None:
            plant_id = int(machine["plant_id"])
    ensure_new_code(db, "sequence_plans", code, "sequence plan")
    return _persist_plan(
        db,
        actor,
        code,
        plant_id,
        machine_id,
        jobs,
        changeover_rules.stored_matrix(db, plant_code),
        start_state,
        tardiness_weight,
    )


@mutation
def plan_from_queue(
    db: Database,
    actor: str,
    code: str,
    plant_code: str | None = None,
    machine_code: str | None = None,
    soil_class: str = "medium",
    tardiness_weight: int = 1,
) -> Row:
    """Optimise the queued wash batches, FIFO being queue order."""
    v.require_choice(soil_class, SOIL_CLASSES, "soil class")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    rows = db.query(
        "SELECT code, program FROM wash_batches WHERE status = 'queued'"
        " AND (? IS NULL OR plant_id = ?) ORDER BY created_at, id",
        (plant_id, plant_id),
    )
    if not rows:
        raise StateError("no queued wash batches to sequence")
    jobs = [
        SeqJob(
            code=str(row["code"]),
            program=str(row["program"]),
            soil_class="infectious" if row["program"] == "thermal_disinfect" else soil_class,
            processing_minutes=DEFAULT_CYCLE_MINUTES[str(row["program"])],
        )
        for row in rows
    ]
    # create_plan is itself a mutation; nested calls join this transaction.
    return create_plan(
        db,
        actor,
        code,
        jobs,
        plant_code=plant_code,
        machine_code=machine_code,
        tardiness_weight=tardiness_weight,
    )


def get_plan(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "sequence plan", "plan code")
    row["lines"] = plan_lines(db, code)
    return row


def plan_lines(db: Database, code: str) -> list[Row]:
    row = fetch_by_code(db, "SELECT id FROM sequence_plans WHERE code = ?", code, "sequence plan")
    return db.query(
        "SELECT position, batch_code, program, soil_class, processing_minutes,"
        " setup_minutes, start_offset_minutes, finish_offset_minutes,"
        " due_offset_minutes, tardiness_minutes FROM sequence_plan_lines"
        " WHERE plan_id = ? ORDER BY position",
        (row["id"],),
    )


def list_plans(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PLAN_STATUSES)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR s.status = ?)"
        " ORDER BY s.created_at, s.code LIMIT ?",
        (plant_code, plant_code, status, status, limit),
    )


def compare_plan(db: Database, code: str) -> Row:
    """Stored optimised totals against the stored FIFO baseline."""
    plan = get_plan(db, code)
    return {
        "code": code,
        "status": plan["status"],
        "method": plan["method"],
        "job_count": plan["job_count"],
        "fifo_makespan_minutes": plan["fifo_makespan_minutes"],
        "makespan_minutes": plan["makespan_minutes"],
        "fifo_changeover_minutes": plan["fifo_changeover_minutes"],
        "changeover_minutes": plan["changeover_minutes"],
        "fifo_objective_minutes": plan["fifo_objective_minutes"],
        "objective_minutes": plan["objective_minutes"],
        "saving_minutes": plan["saving_minutes"],
        "tardiness_minutes": plan["tardiness_minutes"],
        "late_jobs": plan["late_jobs"],
        "order": [str(line["batch_code"]) for line in plan["lines"]],
    }


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Apply or cancel a plan; applying pins wash batches to the machine."""
    status = v.require_choice(status, PLAN_STATUSES, "status")
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), status, _TRANSITIONS, "sequence plan", code)
    pinned = 0
    if status == "applied" and plan["machine_id"] is not None:
        for line in plan["lines"]:
            cursor = db.execute(
                "UPDATE wash_batches SET machine_id = ?, machine = ?"
                " WHERE code = ? AND status = 'queued'",
                (plan["machine_id"], plan["machine_code"], line["batch_code"]),
            )
            pinned += int(cursor.rowcount or 0)
    db.execute("UPDATE sequence_plans SET status = ? WHERE id = ?", (status, plan["id"]))
    db.audit(
        actor,
        "sequence.plan_status",
        "sequence_plan",
        int(plan["id"]),
        {"code": code, "from": plan["status"], "to": status, "pinned_batches": pinned},
    )
    updated = get_plan(db, code)
    updated["pinned_batches"] = pinned
    return updated
