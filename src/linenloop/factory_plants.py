"""Plants, production lines and shifts.

The plant is the billing and compliance boundary; lines and shifts
are where its people actually work, and every later record --
worker, locker, charge line -- names them so cost and compliance
land on the line that caused them. A paint line carries the
contamination class of its zone, and only a paint line may: a
class claimed by an assembly line would let lint-free garments be
validated against the wrong ceiling. Shifts may run past midnight
(ends before starts is a night shift, not an error); a shift that
starts and ends at the same minute is refused.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.factory_common import (
    CONTAMINATION_CLASSES,
    require_count,
    stamp,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

PLANT_KINDS = ("auto_assembly", "component", "paint_only", "general_mfg")
PLANT_STATUSES = ("active", "suspended", "closed")
_PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
LINE_KINDS = ("paint", "body", "assembly", "machining", "electronics", "logistics")
LINE_STATUSES = ("active", "suspended", "retired")
_LINE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
SHIFT_STATUSES = ("active", "retired")

_PLANT_SELECT = "SELECT x.* FROM factory_plants x"
_LINE_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM factory_lines x"
    " JOIN factory_plants p ON p.id = x.plant_id"
)
_SHIFT_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM factory_shifts x"
    " JOIN factory_plants p ON p.id = x.plant_id"
)


@mutation
def add_plant(db: Database, actor: str, code: str, name: str, plant_kind: str) -> Row:
    code = v.require_code(code, "plant code")
    create_coded(
        db,
        actor,
        "factory_plants",
        "factory_plant",
        "plant",
        {
            "code": code,
            "name": v.require_text(name, "plant name"),
            "plant_kind": v.require_choice(plant_kind, PLANT_KINDS, "plant kind"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_plant(db, code)


def get_plant(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PLANT_SELECT, code, "plant")


def list_plants(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLANT_STATUSES)
    return list_select(db, _PLANT_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_plant_status(db: Database, actor: str, code: str, status: str) -> Row:
    plant = get_plant(db, code)
    move_status(
        db, actor, "factory_plants", "factory_plant", "plant", plant, status, _PLANT_TRANSITIONS
    )
    return get_plant(db, code)


def require_active_plant(db: Database, code: str) -> Row:
    """The plant new factory work may attach to, or a loud refusal."""
    plant = get_plant(db, code)
    require_active_row(plant, "plant", code)
    return plant


@mutation
def add_line(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    line_kind: str,
    zone_class: str = "none",
) -> Row:
    code = v.require_code(code, "line code")
    kind = v.require_choice(line_kind, LINE_KINDS, "line kind")
    zone = v.require_choice(zone_class, CONTAMINATION_CLASSES, "zone class")
    if kind == "paint" and zone == "none":
        raise ValidationError("a paint line must name its contamination zone class")
    if kind != "paint" and zone != "none":
        raise ValidationError(f"only a paint line carries a zone class; {kind} lines do not")
    plant = require_active_plant(db, plant_code)
    create_coded(
        db,
        actor,
        "factory_lines",
        "factory_line",
        "line",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "name": v.require_text(name, "line name"),
            "line_kind": kind,
            "zone_class": zone,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_line(db, code)


def get_line(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LINE_SELECT, code, "line")


def list_lines(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LINE_STATUSES)
    return list_select(
        db, _LINE_SELECT, "x.code", limit, ("p.code", plant_code or None), ("x.status", cleaned)
    )


@mutation
def set_line_status(db: Database, actor: str, code: str, status: str) -> Row:
    line = get_line(db, code)
    move_status(db, actor, "factory_lines", "factory_line", "line", line, status, _LINE_TRANSITIONS)
    return get_line(db, code)


def require_line_at_plant(db: Database, code: str, plant_id: int) -> Row:
    """An active line belonging to ``plant_id``, or a loud refusal."""
    line = get_line(db, code)
    if int(line["plant_id"]) != plant_id:
        raise ValidationError(f"line {code} belongs to a different plant")
    if line["status"] != "active":
        raise StateError(f"line {code} is {line['status']}; only an active line may be used")
    return line


@mutation
def add_shift(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    starts_at: str,
    ends_at: str,
    headcount: int = 0,
) -> Row:
    code = v.require_code(code, "shift code")
    starts = v.require_time(starts_at, "shift start")
    ends = v.require_time(ends_at, "shift end")
    if starts == ends:
        raise ValidationError("a shift cannot start and end at the same minute")
    plant = require_active_plant(db, plant_code)
    create_coded(
        db,
        actor,
        "factory_shifts",
        "factory_shift",
        "shift",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "name": v.require_text(name, "shift name"),
            "starts_at": starts,
            "ends_at": ends,
            "headcount": require_count(headcount, "shift headcount"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_shift(db, code)


def get_shift(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SHIFT_SELECT, code, "shift")


def list_shifts(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SHIFT_STATUSES)
    return list_select(
        db, _SHIFT_SELECT, "x.code", limit, ("p.code", plant_code or None), ("x.status", cleaned)
    )


def require_shift_at_plant(db: Database, code: str, plant_id: int) -> Row:
    """An active shift belonging to ``plant_id``, or a loud refusal."""
    shift = get_shift(db, code)
    if int(shift["plant_id"]) != plant_id:
        raise ValidationError(f"shift {code} belongs to a different plant")
    if shift["status"] != "active":
        raise StateError(f"shift {code} is {shift['status']}; only an active shift may be used")
    return shift
