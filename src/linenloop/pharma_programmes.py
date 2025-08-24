"""GMP garment programmes: a set, a change rule, a price per set.

A programme binds one customer, plant and cleanroom grade to the
garment set worn in that grade (coverall, hood, boots, gloves --
item lines with a role and a quantity per set), the change-frequency
rule (per entry, per shift, daily, or on a wear-minute cap), whether
sets must arrive sterile, and the price per set in integer cents.
Activation is the gate: the grade must be active and the set must
have at least one garment line, because an active programme with no
set would let batches be planned against nothing. Retiring refuses
while batches are still open against the programme.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.pharma_common import (
    audit_row,
    create_row,
    customer_row,
    effective_range,
    fetch_coded,
    insert_child_row,
    item_row,
    list_rows,
    move_row_status,
    require_active_row,
    require_cents,
    require_count,
    resolve_plant,
    stamp,
)
from linenloop.pharma_grades import get_grade

CHANGE_FREQUENCIES = ("per_entry", "per_shift", "daily", "weekly")
GARMENT_ROLES = ("coverall", "hood", "boots", "gloves", "mask", "goggles", "frock", "other")
PROGRAMME_STATUSES = ("draft", "active", "suspended", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
_SELECT = (
    "SELECT x.*, cu.code AS customer_code, p.code AS plant_code,"
    " g.code AS grade_code, g.system AS grade_system,"
    " g.class_label AS grade_class"
    " FROM pharma_programmes x"
    " JOIN customers cu ON cu.id = x.customer_id"
    " JOIN plants p ON p.id = x.plant_id"
    " JOIN pharma_cleanroom_grades g ON g.id = x.grade_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    customer_code: str,
    plant_code: str,
    grade_code: str,
    change_frequency: str,
    max_wear_minutes: int,
    changes_per_shift: int,
    price_per_set_cents: int,
    effective_from: str,
    sterile_required: bool = False,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "programme code")
    frequency = v.require_choice(change_frequency, CHANGE_FREQUENCIES, "change frequency")
    wear = require_count(max_wear_minutes, "max wear minutes", 1, 10_080)
    changes = require_count(changes_per_shift, "changes per shift", 1, 100)
    if frequency == "per_entry" and changes < 1:  # pragma: no cover - bounds above
        raise ValidationError("per-entry programmes change at least once per shift")
    if type(sterile_required) is not bool:
        raise ValidationError(f"sterile required must be a flag: {sterile_required!r}")
    price = require_cents(price_per_set_cents, "price per set cents", 1)
    eff_from, eff_to = effective_range(effective_from, effective_to or None)
    customer = customer_row(db, customer_code)
    plant = resolve_plant(db, plant_code)
    grade = get_grade(db, grade_code)
    create_row(
        db,
        actor,
        "pharma_programmes",
        "pharma_programme",
        "programme",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "customer_id": int(customer["id"]),
            "plant_id": int(plant["id"]),
            "grade_id": int(grade["id"]),
            "change_frequency": frequency,
            "max_wear_minutes": wear,
            "changes_per_shift": changes,
            "sterile_required": 1 if sterile_required else 0,
            "price_per_set_cents": price,
            "effective_from": eff_from.isoformat(),
            "effective_to": eff_to.isoformat() if eff_to else None,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    row = fetch_coded(db, _SELECT, code, "programme")
    garments = db.query(
        "SELECT g.*, i.code AS item_code FROM pharma_programme_garments g"
        " JOIN items i ON i.id = g.item_id WHERE g.programme_id = ?"
        " ORDER BY g.role, i.code",
        (row["id"],),
    )
    row["garments"] = garments
    row["pieces_per_set"] = sum(int(g["quantity_per_set"]) for g in garments)
    return row


def list_programmes(
    db: Database,
    status: str | None = None,
    customer_code: str | None = None,
    grade_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("cu.code", customer_code or None),
        ("g.code", grade_code or None),
    )


@mutation
def add_garment(
    db: Database,
    actor: str,
    programme_code: str,
    item_code: str,
    role: str,
    quantity_per_set: int,
) -> Row:
    programme = get_programme(db, programme_code)
    if str(programme["status"]) == "retired":
        raise ConflictError(f"programme {programme_code} is retired; its set is frozen")
    item = item_row(db, item_code)
    role = v.require_choice(role, GARMENT_ROLES, "garment role")
    quantity = require_count(quantity_per_set, "quantity per set", 1, 100)
    existing = db.query_one(
        "SELECT id FROM pharma_programme_garments WHERE programme_id = ? AND item_id = ?",
        (programme["id"], item["id"]),
    )
    if existing:
        raise ConflictError(
            f"programme {programme_code} already carries item {item_code} in its set"
        )
    insert_child_row(
        db,
        "pharma_programme_garments",
        {
            "programme_id": int(programme["id"]),
            "item_id": int(item["id"]),
            "role": role,
            "quantity_per_set": quantity,
        },
    )
    audit_row(
        db,
        actor,
        "pharma_programme.garment_add",
        "pharma_programme",
        int(programme["id"]),
        {
            "code": programme_code,
            "item_code": item_code,
            "role": role,
            "quantity_per_set": quantity,
        },
    )
    return get_programme(db, programme_code)


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    target = status.strip().lower()
    if target == "active":
        grade = get_grade(db, str(programme["grade_code"]))
        require_active_row(grade, "grade", str(programme["grade_code"]))
        if not programme["garments"]:
            raise ConflictError(
                f"programme {code} has no garment lines; a set must name"
                " at least one garment before activation"
            )
    if target == "retired":
        open_batches = db.query_one(
            "SELECT COUNT(*) AS n FROM pharma_sterilisation_batches"
            " WHERE programme_id = ? AND status IN ('planned', 'processed', 'quarantine')",
            (programme["id"],),
        )
        if open_batches and int(open_batches["n"]):
            raise ConflictError(
                f"programme {code} has {open_batches['n']} open batch(es);"
                " release or reject them before retiring"
            )
    move_row_status(
        db,
        actor,
        "pharma_programmes",
        "pharma_programme",
        "programme",
        programme,
        status,
        _TRANSITIONS,
    )
    return get_programme(db, code)


def sets_required(
    programme: Row, operators: int, shifts: int, entries_per_shift: int = 1
) -> dict[str, object]:
    """Sets a staffing plan consumes under the programme's change rule.

    Per-entry changes multiply by entries; every other frequency
    changes ``changes_per_shift`` times. Exact integer arithmetic,
    priced at the programme's set price.
    """
    operators = require_count(operators, "operators", 0, 100_000)
    shifts = require_count(shifts, "shifts", 0, 10_000)
    entries = require_count(entries_per_shift, "entries per shift", 1, 100)
    per_shift = (
        entries
        if str(programme["change_frequency"]) == "per_entry"
        else int(programme["changes_per_shift"])
    )
    sets = operators * shifts * per_shift
    return {
        "programme_code": programme["code"],
        "change_frequency": programme["change_frequency"],
        "changes_per_operator_shift": per_shift,
        "sets_required": sets,
        "total_cents": sets * int(programme["price_per_set_cents"]),
    }
