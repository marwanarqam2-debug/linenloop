"""Cold-chain garment programmes: thermal ratings for cold stores.

A programme dresses one cold zone: chilled, frozen or deep-frozen,
stated as a temperature band in deci-degrees Celsius so -250 is
-25.0 C and no float ever enters. The band must be possible for
the zone -- a frozen store whose warm end is above -18.0 C is not
frozen -- and the ensemble must carry a minimum insulation for the
zone, in milli-clo. Garment lines each contribute their clo rating
once (a second pair of gloves is a spare, not double insulation),
and activation refuses an ensemble whose total clo falls short of
the requirement. Rotation and rest minutes state the exposure
discipline :mod:`linenloop.depot_cold_ops` records against, and
the inspection interval and failure ceiling state how the ensemble
is proved, periodically, still to be the ensemble that was rated.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    garment_code,
    insert_child_row,
    require_bps,
    require_cents,
    require_count,
    stamp,
)
from linenloop.depot_sites import require_active_depot
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
)

ZONE_KINDS = ("chilled", "frozen", "deep_frozen")
# zone -> (coldest possible band floor, warmest possible band ceiling,
# minimum ensemble insulation), deci-degrees Celsius and milli-clo.
_ZONE_RULES: dict[str, tuple[int, int, int]] = {
    "chilled": (-100, 80, 800),
    "frozen": (-400, -180, 1800),
    "deep_frozen": (-600, -250, 2500),
}
COLD_STATUSES = ("draft", "active", "suspended", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM depot_cold_programmes x"
    " JOIN depot_sites d ON d.id = x.depot_id"
)


def require_deci_c(value: int, field: str) -> int:
    return v.require_strict_int(value, field, -600, 200, noun="deci-degrees Celsius")


def require_clo(value: int, field: str) -> int:
    return v.require_strict_int(value, field, 0, 10_000, noun="milli-clo")


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    name: str,
    zone_kind: str,
    temp_min_deci_c: int,
    temp_max_deci_c: int,
    required_clo_milli: int,
    rotation_minutes: int,
    rest_minutes: int,
    inspection_interval_days: int,
    max_fail_bps: int = 0,
    weekly_charge_cents: int = 0,
) -> Row:
    zone = v.require_choice(zone_kind, ZONE_KINDS, "zone kind")
    temp_min = require_deci_c(temp_min_deci_c, "minimum temperature deci-C")
    temp_max = require_deci_c(temp_max_deci_c, "maximum temperature deci-C")
    if temp_max <= temp_min:
        raise ValidationError(f"cold zone band {temp_min}..{temp_max} deci-C is empty or reversed")
    floor, ceiling, min_clo = _ZONE_RULES[zone]
    if temp_min < floor or temp_max > ceiling:
        raise ValidationError(
            f"{zone} zone band must sit inside {floor}..{ceiling} deci-C;"
            f" {temp_min}..{temp_max} is not a {zone} store"
        )
    required_clo = require_clo(required_clo_milli, "required clo milli")
    if required_clo < min_clo:
        raise ValidationError(
            f"{zone} ensemble needs at least {min_clo} milli-clo;"
            f" {required_clo} under-rates the zone"
        )
    depot = require_active_depot(db, depot_code)
    create_coded(
        db,
        actor,
        "depot_cold_programmes",
        "depot_cold_programme",
        "cold-chain programme",
        {
            "code": v.require_code(code, "cold-chain programme code"),
            "depot_id": int(depot["id"]),
            "name": v.require_text(name, "programme name"),
            "zone_kind": zone,
            "temp_min_deci_c": temp_min,
            "temp_max_deci_c": temp_max,
            "required_clo_milli": required_clo,
            "rotation_minutes": require_count(rotation_minutes, "rotation minutes", 15, 240),
            "rest_minutes": require_count(rest_minutes, "rest minutes", 5, 120),
            "inspection_interval_days": require_count(
                inspection_interval_days, "inspection interval days", 1, 365
            ),
            "max_fail_bps": require_bps(max_fail_bps, "maximum fail bps", 5000),
            "weekly_charge_cents": require_cents(weekly_charge_cents, "weekly charge cents"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def programme_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "cold-chain programme")


def get_programme(db: Database, code: str) -> Row:
    programme = programme_row(db, code)
    programme["garments"] = list_child_rows(
        db, "depot_cold_garments", "programme_id", int(programme["id"]), 500
    )
    latest = db.query_one(
        "SELECT inspected_on, result, next_due_on FROM depot_cold_inspections"
        " WHERE programme_id = ? ORDER BY inspected_on DESC, id DESC LIMIT 1",
        (programme["id"],),
    )
    programme["latest_inspection_on"] = str(latest["inspected_on"]) if latest else ""
    programme["latest_inspection_result"] = str(latest["result"]) if latest else ""
    programme["inspection_due_on"] = str(latest["next_due_on"]) if latest else ""
    programme["clo_headroom_milli"] = int(programme["total_clo_milli"]) - int(
        programme["required_clo_milli"]
    )
    return programme


def list_programmes(
    db: Database, depot_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, COLD_STATUSES)
    return list_select(
        db,
        _SELECT,
        "d.code, x.zone_kind, x.code",
        limit,
        ("d.code", depot_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_garment(
    db: Database,
    actor: str,
    programme_code: str,
    garment: str,
    garment_name: str,
    clo_milli: int,
    qty_per_wearer: int = 1,
    replacement_cents: int = 0,
) -> Row:
    garment = garment_code(garment)
    clo = require_clo(clo_milli, "garment clo milli")
    if clo == 0:
        raise ValidationError("a cold-chain garment rated 0 milli-clo insulates nothing")
    programme = programme_row(db, programme_code)
    if programme["status"] != "draft":
        raise StateError(
            f"cold-chain programme {programme_code} is {programme['status']};"
            " garment lines need a draft programme"
        )
    if db.query_one(
        "SELECT id FROM depot_cold_garments WHERE programme_id = ? AND garment_code = ?",
        (programme["id"], garment),
    ):
        raise ConflictError(
            f"cold-chain programme {programme_code} already carries garment {garment}"
        )
    insert_child_row(
        db,
        "depot_cold_garments",
        {
            "programme_id": int(programme["id"]),
            "garment_code": garment,
            "garment_name": v.require_text(garment_name, "garment name"),
            "clo_milli": clo,
            "qty_per_wearer": require_count(qty_per_wearer, "quantity per wearer", 1, 10),
            "replacement_cents": require_cents(replacement_cents, "replacement cents"),
        },
    )
    # Clo is a property of the ensemble layer, not of the spare:
    # quantity never multiplies insulation.
    db.execute(
        "UPDATE depot_cold_programmes SET total_clo_milli = total_clo_milli + ? WHERE id = ?",
        (clo, programme["id"]),
    )
    audit_row(
        db,
        actor,
        "depot_cold_programme.garment_add",
        "depot_cold_programme",
        int(programme["id"]),
        {"code": programme_code, "garment_code": garment, "clo_milli": clo},
    )
    return get_programme(db, programme_code)


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = programme_row(db, code)
    if status.strip().lower() == "active" and int(programme["total_clo_milli"]) < int(
        programme["required_clo_milli"]
    ):
        raise StateError(
            f"cold-chain programme {code} rates {programme['total_clo_milli']} milli-clo"
            f" against a {programme['required_clo_milli']} requirement;"
            " add insulation before activating"
        )
    move_status(
        db,
        actor,
        "depot_cold_programmes",
        "depot_cold_programme",
        "cold-chain programme",
        programme,
        status,
        _TRANSITIONS,
    )
    return get_programme(db, code)
