"""Line-balance studies: persisted tasks, assignments and verdicts.

A study fixes the shift's available minutes and demand, collects the
line's tasks (times may be pulled from published labour standards so
the balance and the time study cannot drift apart), and balances
them against takt. Rebalancing replaces the assignment wholesale;
adding a task after a balance sends the study back to draft and
clears the assignment, because a stale balance presented as current
is worse than no balance.
"""

from __future__ import annotations

from collections.abc import Sequence

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.labour_operations import get_operation
from linenloop.line_balancing import (
    METHODS,
    TaskSpec,
    balance,
    takt_milli_minutes,
    validate_tasks,
    what_if_demand,
)
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code

STUDY_STATUSES = ("draft", "balanced", "finalised", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("balanced", "cancelled"),
    "balanced": ("draft", "finalised", "cancelled"),
    "finalised": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT s.*, p.code AS plant_code FROM line_balance_studies s"
    " LEFT JOIN plants p ON p.id = s.plant_id"
)


@mutation
def create_study(
    db: Database,
    actor: str,
    code: str,
    name: str,
    available_minutes: int,
    demand_units: int,
    plant_code: str | None = None,
) -> Row:
    code = v.require_code(code, "study code")
    takt = takt_milli_minutes(available_minutes, demand_units)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "line_balance_studies", code, "line balance study")
    cursor = db.execute(
        "INSERT INTO line_balance_studies (code, plant_id, name, available_minutes,"
        " demand_units, takt_milli_minutes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            v.require_text(name, "name"),
            available_minutes,
            demand_units,
            takt,
            actor,
            utc_now(),
        ),
    )
    study_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "linebalance.study_create",
        "line_balance_study",
        study_id,
        {
            "code": code,
            "available_minutes": available_minutes,
            "demand_units": demand_units,
        },
    )
    return get_study(db, code)


def get_study(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE s.code = ?", code, "line balance study", "study code")
    row["tasks"] = list_tasks(db, code)
    row["assignments"] = list_assignments(db, code)
    return row


def list_studies(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, STUDY_STATUSES)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR s.status = ?)"
        " ORDER BY s.created_at, s.code LIMIT ?",
        (plant_code, plant_code, status, status, limit),
    )


def _editable_study(db: Database, code: str) -> Row:
    study = get_study(db, code)
    if study["status"] in ("finalised", "cancelled"):
        raise StateError(f"line balance study {code} is {study['status']}")
    return study


@mutation
def add_task(
    db: Database,
    actor: str,
    study_code: str,
    code: str,
    name: str,
    standard_milli_minutes: int = 0,
    predecessors: Sequence[str] = (),
    operation_code: str | None = None,
) -> Row:
    """Add one task; time comes from the argument or a labour standard."""
    study = _editable_study(db, study_code)
    code = v.require_code(code, "task code")
    v.require_int(standard_milli_minutes, "standard milli-minutes", 0, 100000000)
    if operation_code:
        operation = get_operation(db, operation_code)
        if not standard_milli_minutes:
            standard_milli_minutes = int(operation["standard_milli_minutes"])
            if not standard_milli_minutes:
                raise StateError(f"operation {operation_code} has no published standard to pull")
    if not standard_milli_minutes:
        raise StateError("a task needs standard milli-minutes or an operation with a standard")
    cleaned_predecessors = tuple(v.require_code(p, "predecessor code") for p in predecessors)
    if code in cleaned_predecessors:
        raise ConflictError(f"task {code} cannot precede itself")
    existing = {str(task["code"]) for task in study["tasks"]}
    if code in existing:
        raise ConflictError(f"study {study_code} already has task {code}")
    # Predecessors may be added later; the cycle/unknown check runs at
    # balance time over the whole graph.
    cursor = db.execute(
        "INSERT INTO line_tasks (study_id, code, name, standard_milli_minutes,"
        " predecessors, operation_code) VALUES (?, ?, ?, ?, ?, ?)",
        (
            study["id"],
            code,
            v.require_text(name, "name", 100),
            standard_milli_minutes,
            ",".join(cleaned_predecessors),
            operation_code or "",
        ),
    )
    task_id = int(cursor.lastrowid or 0)
    if study["status"] == "balanced":
        db.execute("DELETE FROM line_assignments WHERE study_id = ?", (study["id"],))
        db.execute(
            "UPDATE line_balance_studies SET status = 'draft', stations_used = 0,"
            " balance_efficiency_bps = 0, idle_milli_minutes = 0, method = ''"
            " WHERE id = ?",
            (study["id"],),
        )
    db.audit(
        actor,
        "linebalance.task_add",
        "line_balance_study",
        int(study["id"]),
        {"code": study_code, "task": code, "task_id": task_id},
    )
    return get_study(db, study_code)


def list_tasks(db: Database, study_code: str) -> list[Row]:
    study = fetch_by_code(
        db,
        "SELECT id FROM line_balance_studies WHERE code = ?",
        study_code,
        "line balance study",
    )
    return db.query(
        "SELECT code, name, standard_milli_minutes, predecessors, operation_code"
        " FROM line_tasks WHERE study_id = ? ORDER BY code",
        (study["id"],),
    )


def task_specs(db: Database, study_code: str) -> tuple[TaskSpec, ...]:
    return validate_tasks(
        tuple(
            TaskSpec(
                code=str(task["code"]),
                name=str(task["name"]),
                standard_milli_minutes=int(task["standard_milli_minutes"]),
                predecessors=tuple(p for p in str(task["predecessors"]).split(",") if p),
            )
            for task in list_tasks(db, study_code)
        )
    )


def list_assignments(db: Database, study_code: str) -> list[Row]:
    study = fetch_by_code(
        db,
        "SELECT id FROM line_balance_studies WHERE code = ?",
        study_code,
        "line balance study",
    )
    return db.query(
        "SELECT a.task_code, a.station_number, a.position,"
        " t.standard_milli_minutes FROM line_assignments a"
        " JOIN line_tasks t ON t.study_id = a.study_id AND t.code = a.task_code"
        " WHERE a.study_id = ? ORDER BY a.station_number, a.position",
        (study["id"],),
    )


@mutation
def balance_study(db: Database, actor: str, study_code: str, method: str = "best") -> Row:
    """Balance the study's tasks and persist the assignment."""
    v.require_choice(method, METHODS, "method")
    study = _editable_study(db, study_code)
    result = balance(task_specs(db, study_code), int(study["takt_milli_minutes"]), method)
    db.execute("DELETE FROM line_assignments WHERE study_id = ?", (study["id"],))
    for assignment in result["assignments"]:
        db.execute(
            "INSERT INTO line_assignments (study_id, task_code, station_number, position)"
            " VALUES (?, ?, ?, ?)",
            (
                study["id"],
                assignment["task_code"],
                assignment["station_number"],
                assignment["position"],
            ),
        )
    db.execute(
        "UPDATE line_balance_studies SET status = 'balanced', stations_used = ?,"
        " theoretical_stations = ?, balance_efficiency_bps = ?,"
        " idle_milli_minutes = ?, bottleneck_station = ?, method = ?,"
        " balanced_at = ? WHERE id = ?",
        (
            result["stations_used"],
            result["theoretical_stations"],
            result["balance_efficiency_bps"],
            result["idle_milli_minutes"],
            result["bottleneck_station"],
            result["method"],
            utc_now(),
            study["id"],
        ),
    )
    db.audit(
        actor,
        "linebalance.balance",
        "line_balance_study",
        int(study["id"]),
        {
            "code": study_code,
            "method": result["method"],
            "stations_used": result["stations_used"],
            "balance_efficiency_bps": result["balance_efficiency_bps"],
        },
    )
    result["code"] = study_code
    result["status"] = "balanced"
    return result


def what_if(db: Database, study_code: str, demands: Sequence[int]) -> list[Row]:
    study = get_study(db, study_code)
    return what_if_demand(task_specs(db, study_code), int(study["available_minutes"]), demands)


@mutation
def set_study_status(db: Database, actor: str, study_code: str, status: str) -> Row:
    status = v.require_choice(status, STUDY_STATUSES, "status")
    study = get_study(db, study_code)
    check_transition(str(study["status"]), status, _TRANSITIONS, "line balance study", study_code)
    if status == "balanced":
        raise StateError("balance the study to reach 'balanced'; it is not set directly")
    db.execute("UPDATE line_balance_studies SET status = ? WHERE id = ?", (status, study["id"]))
    db.audit(
        actor,
        "linebalance.study_status",
        "line_balance_study",
        int(study["id"]),
        {"code": study_code, "from": study["status"], "to": status},
    )
    return get_study(db, study_code)
