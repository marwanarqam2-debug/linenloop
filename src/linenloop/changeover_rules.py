"""Changeover rules and the stored changeover matrix."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.batch_sequencing import (
    Matrix,
    State,
    changeover_minutes,
    validate_state,
)
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.items import WASH_PROGRAMS
from linenloop.plants import get_plant
from linenloop.production_common import SOIL_CLASSES


@mutation
def set_changeover_rule(
    db: Database,
    actor: str,
    from_program: str,
    to_program: str,
    from_soil: str,
    to_soil: str,
    setup_minutes: int,
    plant_code: str | None = None,
    rinse_required: bool = False,
) -> Row:
    """Store (or replace) one matrix cell; no plant = all-plants rule."""
    from_state = validate_state((from_program, from_soil), "from")
    to_state = validate_state((to_program, to_soil), "to")
    v.require_int(setup_minutes, "setup minutes", 0, 10080)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else 0
    db.execute(
        "INSERT INTO changeover_rules (plant_id, from_program, to_program, from_soil,"
        " to_soil, setup_minutes, rinse_required, actor, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(plant_id, from_program, to_program, from_soil, to_soil)"
        " DO UPDATE SET setup_minutes = excluded.setup_minutes,"
        " rinse_required = excluded.rinse_required, actor = excluded.actor,"
        " updated_at = excluded.updated_at",
        (
            plant_id,
            from_state[0],
            to_state[0],
            from_state[1],
            to_state[1],
            setup_minutes,
            1 if rinse_required else 0,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "sequence.changeover_rule",
        "changeover_rule",
        None,
        {
            "plant": plant_code or "",
            "from": list(from_state),
            "to": list(to_state),
            "setup_minutes": setup_minutes,
            "rinse_required": rinse_required,
        },
    )
    row = db.query_one(
        "SELECT * FROM changeover_rules WHERE plant_id = ? AND from_program = ?"
        " AND to_program = ? AND from_soil = ? AND to_soil = ?",
        (plant_id, from_state[0], to_state[0], from_state[1], to_state[1]),
    )
    if row is None:  # pragma: no cover - just upserted
        raise StateError("changeover rule vanished after upsert")
    row["plant_code"] = plant_code or ""
    return row


def list_changeover_rules(
    db: Database, plant_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    return db.query(
        "SELECT r.*, COALESCE(p.code, '') AS plant_code FROM changeover_rules r"
        " LEFT JOIN plants p ON p.id = r.plant_id"
        " WHERE (? IS NULL OR r.plant_id IN (0, ?))"
        " ORDER BY r.plant_id, r.from_program, r.from_soil, r.to_program, r.to_soil"
        " LIMIT ?",
        (plant_id, plant_id, limit),
    )


def stored_matrix(db: Database, plant_code: str | None = None) -> dict[tuple[State, State], int]:
    """Effective override matrix: plant rules beat all-plants rules."""
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else 0
    rows = db.query(
        "SELECT * FROM changeover_rules WHERE plant_id IN (0, ?) ORDER BY plant_id",
        (plant_id,),
    )
    matrix: dict[tuple[State, State], int] = {}
    for row in rows:  # plant rows sort last and overwrite defaults
        matrix[
            (
                (str(row["from_program"]), str(row["from_soil"])),
                (str(row["to_program"]), str(row["to_soil"])),
            )
        ] = int(row["setup_minutes"])
    return matrix


def matrix_report(
    db: Database, plant_code: str | None = None, from_program: str | None = None
) -> list[Row]:
    """The full effective matrix (stored rules over defaults), one row a cell."""
    if from_program is not None:
        v.require_choice(from_program, WASH_PROGRAMS, "from program")
    matrix: Matrix = stored_matrix(db, plant_code)
    rows: list[Row] = []
    for fp in WASH_PROGRAMS:
        if from_program is not None and fp != from_program:
            continue
        for fs in SOIL_CLASSES:
            for tp in WASH_PROGRAMS:
                for ts in SOIL_CLASSES:
                    rows.append(
                        {
                            "from_program": fp,
                            "from_soil": fs,
                            "to_program": tp,
                            "to_soil": ts,
                            "setup_minutes": changeover_minutes(matrix, (fp, fs), (tp, ts)),
                            "source": "rule" if ((fp, fs), (tp, ts)) in matrix else "default",
                        }
                    )
    return rows
