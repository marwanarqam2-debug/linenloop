"""Theatre procedure types and their sterile pack lists.

A procedure declares specialty, duration, turnover and a pack list
of mandatory and optional pack types. Lists change while draft;
retiring with booked cases is refused. Costs are exact cents."""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.healthcare_common import (
    count_rows,
    insert_row,
    move_status,
    require_count,
    require_flag,
    upsert_line,
)
from linenloop.pack_types import get_pack_type
from linenloop.records import ensure_new_code, fetch_by_code, list_select

SPECIALTIES = (
    "general_surgery",
    "orthopaedic",
    "cardiac",
    "neurosurgery",
    "obstetric",
    "gynaecological",
    "urology",
    "ophthalmic",
    "vascular",
    "paediatric",
    "emergency",
    "other",
)
PROCEDURE_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_SELECT = (
    "SELECT pr.*, (SELECT COUNT(*) FROM procedure_pack_lines l"
    "   WHERE l.procedure_id = pr.id) AS line_count,"
    " (SELECT COALESCE(SUM(l.quantity), 0) FROM procedure_pack_lines l"
    "   WHERE l.procedure_id = pr.id AND l.mandatory = 1) AS mandatory_packs,"
    " (SELECT COALESCE(SUM(l.quantity * t.price_cents), 0)"
    "   FROM procedure_pack_lines l"
    "   JOIN sterile_pack_types t ON t.id = l.pack_type_id"
    "   WHERE l.procedure_id = pr.id AND l.mandatory = 1)"
    "   AS mandatory_cost_cents,"
    " (SELECT COALESCE(SUM(l.quantity * t.price_cents), 0)"
    "   FROM procedure_pack_lines l"
    "   JOIN sterile_pack_types t ON t.id = l.pack_type_id"
    "   WHERE l.procedure_id = pr.id AND l.mandatory = 0)"
    "   AS optional_cost_cents"
    " FROM procedure_types pr"
)


@mutation
def create_procedure(
    db: Database,
    actor: str,
    code: str,
    name: str,
    specialty: str,
    duration_minutes: int,
    turnover_minutes: int,
) -> Row:
    code = v.require_code(code, "procedure code")
    ensure_new_code(db, "procedure_types", code, "procedure type")
    procedure_id = insert_row(
        db,
        "procedure_types",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "specialty": v.require_choice(specialty, SPECIALTIES, "specialty"),
            "duration_minutes": require_count(duration_minutes, "duration minutes", 5, 1440),
            "turnover_minutes": require_count(turnover_minutes, "turnover minutes", 0, 240),
            "created_by": actor,
            "created_at": utc_now(),
        },
    )
    db.audit(actor, "procedure.create", "procedure_type", procedure_id, {"code": code})
    return get_procedure(db, code)


def get_procedure(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE pr.code = ?", code, "procedure type", "procedure code"
    )


def list_procedures(
    db: Database,
    specialty: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, PROCEDURE_STATUSES)
    specialty = v.require_choice(specialty, SPECIALTIES, "specialty") if specialty else None
    return list_select(
        db, _SELECT, "pr.code", limit, ("pr.specialty", specialty), ("pr.status", status)
    )


@mutation
def set_procedure_pack_line(
    db: Database,
    actor: str,
    procedure_code: str,
    pack_type_code: str,
    quantity: int,
    mandatory: bool = True,
) -> Row:
    procedure = get_procedure(db, procedure_code)
    if procedure["status"] != "draft":
        raise StateError(
            f"procedure {procedure_code} is {procedure['status']}; pack lists change while draft"
        )
    pack_type = get_pack_type(db, pack_type_code)
    if pack_type["status"] != "active":
        raise StateError(f"pack type {pack_type_code} is {pack_type['status']}")
    upsert_line(
        db,
        "procedure_pack_lines",
        {"procedure_id": int(procedure["id"]), "pack_type_id": int(pack_type["id"])},
        {
            "quantity": require_count(quantity, "quantity", 1, 1000),
            "mandatory": require_flag(mandatory, "mandatory"),
        },
    )
    db.audit(
        actor,
        "procedure.pack_line",
        "procedure_type",
        int(procedure["id"]),
        {"code": procedure_code, "pack_type": pack_type_code},
    )
    return get_procedure(db, procedure_code)


def list_procedure_pack_lines(db: Database, procedure_code: str) -> list[Row]:
    procedure = get_procedure(db, procedure_code)
    return db.query(
        "SELECT t.code AS pack_type_code, t.name AS pack_type_name,"
        " l.quantity, l.mandatory, t.price_cents,"
        " l.quantity * t.price_cents AS line_cost_cents"
        " FROM procedure_pack_lines l"
        " JOIN sterile_pack_types t ON t.id = l.pack_type_id"
        " WHERE l.procedure_id = ? ORDER BY l.mandatory DESC, t.code",
        (procedure["id"],),
    )


@mutation
def set_procedure_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PROCEDURE_STATUSES, "status")
    procedure = get_procedure(db, code)
    if status == "active" and int(procedure["mandatory_packs"]) == 0:
        raise StateError(f"procedure {code} has no mandatory packs; add a pack list first")
    if status == "retired":
        booked = count_rows(
            db,
            "SELECT COUNT(*) AS n FROM theatre_cases WHERE procedure_id = ?"
            " AND status IN ('scheduled', 'prepared', 'in_progress')",
            (procedure["id"],),
        )
        if booked:
            raise ConflictError(
                f"procedure {code} has {booked} booked case(s);"
                " complete or cancel them before retiring"
            )
    move_status(
        db,
        actor,
        "procedure_types",
        "procedure_type",
        procedure,
        status,
        _TRANSITIONS,
        "procedure type",
    )
    return get_procedure(db, code)
