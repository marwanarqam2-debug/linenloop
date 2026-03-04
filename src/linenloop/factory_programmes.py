"""Workwear programmes per role.

A programme is the contract for one role at one plant: how many
sets each worker holds, how often they change, what a worker-week
costs, and the two technical regimes that make factory workwear
more than uniforms. A paint programme names its contamination
class, so every garment under it must be lint-free to that class.
An ESD programme names the resistance window in exact integer
ohms and the retest interval, so a garment's test verdict is
judged against stated limits, never an operator's memory. A
programme cannot be both paint and ESD -- the booth and the
electronics line impose opposite fabric regimes -- and only one
active programme may cover a role at a plant, so a worker's terms
are never ambiguous. Items itemise a set (coverall, cap, gloves)
with per-item rates; the weekly rate remains the charged figure.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import (
    CONTAMINATION_CLASSES,
    insert_child_row,
    require_cents,
    require_count,
    require_ohms,
    role_code,
    stamp,
)
from linenloop.factory_plants import require_active_plant
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status

GARMENT_KINDS = ("coverall", "jacket_trouser", "coat", "smock", "apron_set")
PROGRAMME_STATUSES = ("draft", "active", "retired")
_PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}

_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM factory_programmes x"
    " JOIN factory_plants p ON p.id = x.plant_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    role: str,
    garment_kind: str,
    sets_per_worker: int = 1,
    changes_per_week: int = 1,
    weekly_rate_cents: int = 0,
    paint_class: str = "none",
    requires_esd: bool = False,
    esd_min_ohms: int = 0,
    esd_max_ohms: int = 0,
    esd_interval_days: int = 0,
) -> Row:
    code = v.require_code(code, "programme code")
    paint = v.require_choice(paint_class, CONTAMINATION_CLASSES, "paint class")
    if paint != "none" and requires_esd:
        raise ValidationError("a programme cannot be both paint-shop and ESD")
    if requires_esd:
        low = require_ohms(esd_min_ohms, "ESD minimum ohms")
        high = require_ohms(esd_max_ohms, "ESD maximum ohms")
        if high <= low:
            raise ValidationError("ESD maximum ohms must exceed the minimum")
        interval = require_count(esd_interval_days, "ESD interval days", 1, 3650)
    else:
        if esd_min_ohms or esd_max_ohms or esd_interval_days:
            raise ValidationError("ESD limits need an ESD programme; this one is not")
        low = high = interval = 0
    plant = require_active_plant(db, plant_code)
    create_coded(
        db,
        actor,
        "factory_programmes",
        "factory_programme",
        "programme",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "name": v.require_text(name, "programme name"),
            "role_code": role_code(role),
            "garment_kind": v.require_choice(garment_kind, GARMENT_KINDS, "garment kind"),
            "sets_per_worker": require_count(sets_per_worker, "sets per worker", 1, 20),
            "changes_per_week": require_count(changes_per_week, "changes per week", 1, 14),
            "weekly_rate_cents": require_cents(weekly_rate_cents, "weekly rate cents"),
            "paint_class": paint,
            "requires_esd": 1 if requires_esd else 0,
            "esd_min_ohms": low,
            "esd_max_ohms": high,
            "esd_interval_days": interval,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "programme")


def programme_detail(db: Database, code: str) -> Row:
    """One programme with its set items and their weekly value."""
    programme = get_programme(db, code)
    items = db.query(
        "SELECT * FROM factory_programme_items WHERE programme_id = ? ORDER BY item_kind",
        (programme["id"],),
    )
    programme["items"] = items
    programme["items_weekly_cents"] = sum(
        int(item["qty_per_set"]) * int(item["unit_rate_cents"]) for item in items
    ) * int(programme["changes_per_week"])
    return programme


def list_programmes(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_select(
        db, _SELECT, "x.code", limit, ("p.code", plant_code or None), ("x.status", cleaned)
    )


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    if status == "active":
        clash = db.query_one(
            "SELECT code FROM factory_programmes WHERE plant_id = ? AND role_code = ?"
            " AND status = 'active' AND id <> ?",
            (programme["plant_id"], programme["role_code"], programme["id"]),
        )
        if clash is not None:
            raise ConflictError(
                f"role {programme['role_code']} already has active programme {clash['code']}"
            )
    move_status(
        db,
        actor,
        "factory_programmes",
        "factory_programme",
        "programme",
        programme,
        status,
        _PROGRAMME_TRANSITIONS,
    )
    return get_programme(db, code)


@mutation
def add_programme_item(
    db: Database,
    actor: str,
    programme_code: str,
    item_kind: str,
    qty_per_set: int = 1,
    unit_rate_cents: int = 0,
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] == "retired":
        raise StateError(f"programme {programme_code} is retired; its set is fixed")
    kind = v.require_text(item_kind, "item kind", 60)
    existing = db.query_one(
        "SELECT id FROM factory_programme_items WHERE programme_id = ? AND item_kind = ?",
        (programme["id"], kind),
    )
    if existing is not None:
        raise ConflictError(f"programme {programme_code} already itemises {kind}")
    insert_child_row(
        db,
        "factory_programme_items",
        {
            "programme_id": int(programme["id"]),
            "item_kind": kind,
            "qty_per_set": require_count(qty_per_set, "quantity per set", 1, 100),
            "unit_rate_cents": require_cents(unit_rate_cents, "unit rate cents"),
        },
    )
    audit_row(
        db,
        actor,
        "factory_programme.item_add",
        "factory_programme",
        int(programme["id"]),
        {"code": programme_code, "item_kind": kind},
    )
    return programme_detail(db, programme_code)


def active_programme_for_role(db: Database, plant_id: int, role: str) -> Row:
    """The one active programme covering a role, or a loud refusal."""
    row = db.query_one(
        f"{_SELECT} WHERE x.plant_id = ? AND x.role_code = ? AND x.status = 'active'",
        (plant_id, role_code(role)),
    )
    if row is None:
        raise ValidationError(f"no active workwear programme covers role {role} at this plant")
    return row
