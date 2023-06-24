"""Labour operations: the catalogue standards are published onto."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code

OPERATION_UNITS = ("piece", "batch", "kg", "load", "trolley")
OPERATION_STATUSES = ("active", "retired")
_OP_SELECT = (
    "SELECT o.*, p.code AS plant_code FROM labour_operations o"
    " LEFT JOIN plants p ON p.id = o.plant_id"
)


@mutation
def add_operation(
    db: Database,
    actor: str,
    code: str,
    name: str,
    plant_code: str | None = None,
    unit: str = "piece",
    standard_milli_minutes: int = 0,
) -> Row:
    """Register an operation, optionally with an inherited standard."""
    code = v.require_code(code, "operation code")
    unit = v.require_choice(unit, OPERATION_UNITS, "unit")
    v.require_int(standard_milli_minutes, "standard milli-minutes", 0, 100000000)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "labour_operations", code, "labour operation")
    cursor = db.execute(
        "INSERT INTO labour_operations (code, plant_id, name, unit,"
        " standard_milli_minutes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            v.require_text(name, "name"),
            unit,
            standard_milli_minutes,
            utc_now(),
        ),
    )
    operation_id = int(cursor.lastrowid or 0)
    if standard_milli_minutes:
        db.execute(
            "INSERT INTO labour_standard_history (operation_id, study_id,"
            " old_milli_minutes, new_milli_minutes, actor, changed_at)"
            " VALUES (?, NULL, 0, ?, ?, ?)",
            (operation_id, standard_milli_minutes, actor, utc_now()),
        )
    db.audit(
        actor,
        "timestudy.operation_add",
        "labour_operation",
        operation_id,
        {"code": code, "unit": unit, "standard_milli_minutes": standard_milli_minutes},
    )
    return get_operation(db, code)


def get_operation(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _OP_SELECT + " WHERE o.code = ?", code, "labour operation", "operation code"
    )


def list_operations(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, OPERATION_STATUSES)
    return db.query(
        _OP_SELECT + " WHERE (? IS NULL OR p.code = ?) AND (? IS NULL OR o.status = ?)"
        " ORDER BY o.code LIMIT ?",
        (plant_code, plant_code, status, status, limit),
    )


@mutation
def retire_operation(db: Database, actor: str, code: str) -> Row:
    operation = get_operation(db, code)
    if operation["status"] == "retired":
        raise StateError(f"operation {code} is already retired")
    open_studies = db.query_one(
        "SELECT COUNT(*) AS n FROM time_studies WHERE operation_id = ? AND status = 'draft'",
        (operation["id"],),
    )
    if open_studies and int(open_studies["n"]) > 0:
        raise ConflictError(f"operation {code} has {open_studies['n']} draft study(ies)")
    db.execute(
        "UPDATE labour_operations SET status = 'retired' WHERE id = ?",
        (operation["id"],),
    )
    db.audit(
        actor,
        "timestudy.operation_retire",
        "labour_operation",
        int(operation["id"]),
        {"code": code},
    )
    return get_operation(db, code)
