"""EV registry and depot chargers.

An EV record electrifies one existing vehicle: the vehicle code
is validated against the vehicle registry, and a vehicle carries
at most one live EV record, so the fleet never double-counts a
van. Battery capacity is nameplate watt-hours with the usable
window stated separately -- charge planning works in usable
energy, battery health against nameplate. A charger sits at a
plant (the depot), states its connector and peak power, and may
carry the depot peak-load cap that charge plans must respect.
Compatibility is connector equality; the effective power is the
lower of vehicle and charger limits, never the higher.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.efleet_common import (
    CONNECTORS,
    require_count,
    require_metres,
    require_power_w,
    require_wh,
    resolve_plant_code,
    resolve_vehicle_code,
    stamp,
)
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

EV_STATUSES = ("draft", "active", "maintenance", "retired")
CHARGER_STATUSES = ("draft", "active", "maintenance", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_EV_SELECT = "SELECT x.* FROM efleet_evs x"
_CHARGER_SELECT = "SELECT x.* FROM efleet_chargers x"


@mutation
def add_ev(
    db: Database,
    actor: str,
    code: str,
    vehicle_code: str,
    name: str,
    connector: str,
    battery_wh: int,
    usable_wh: int,
    rated_range_m: int,
    consumption_wh_per_km: int,
    max_charge_w: int,
    *,
    in_service_on: str = "",
) -> Row:
    code = v.require_code(code, "ev code")
    vehicle = resolve_vehicle_code(db, vehicle_code)
    battery = require_wh(battery_wh, "battery wh", 1)
    usable = require_wh(usable_wh, "usable wh", 1)
    if usable > battery:
        raise ValidationError(f"usable wh {usable} exceeds battery wh {battery} for ev {code}")
    live = db.query_one(
        "SELECT code FROM efleet_evs WHERE vehicle_code = ? AND status != 'retired'",
        (str(vehicle["code"]),),
    )
    if live:
        raise ConflictError(f"vehicle {vehicle['code']} already has live ev record {live['code']}")
    create_coded(
        db,
        actor,
        "efleet_evs",
        "efleet_ev",
        "ev",
        {
            "code": code,
            "vehicle_code": str(vehicle["code"]),
            "name": v.require_text(name, "name"),
            "connector": v.require_choice(connector, CONNECTORS, "connector"),
            "battery_wh": battery,
            "usable_wh": usable,
            "rated_range_m": require_metres(rated_range_m, "rated range m", 1),
            "consumption_wh_per_km": require_count(
                consumption_wh_per_km, "consumption wh per km", 1, 5000
            ),
            "max_charge_w": require_power_w(max_charge_w, "max charge w", 1),
            "in_service_on": (
                v.parse_date(in_service_on, "in service on").isoformat() if in_service_on else ""
            ),
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_ev(db, code)


def get_ev(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _EV_SELECT, code, "ev")


def list_evs(
    db: Database,
    status: str | None = None,
    vehicle_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, EV_STATUSES)
    return list_select(
        db,
        _EV_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.vehicle_code", vehicle_code or None),
    )


@mutation
def set_ev_status(db: Database, actor: str, code: str, status: str) -> Row:
    ev = get_ev(db, code)
    if status == "active":
        vehicle = resolve_vehicle_code(db, str(ev["vehicle_code"]))
        if str(vehicle["status"]) != "active":
            raise ConflictError(
                f"vehicle {vehicle['code']} is {vehicle['status']}; its ev record cannot go active"
            )
    move_status(db, actor, "efleet_evs", "efleet_ev", "ev", ev, status, _TRANSITIONS)
    return get_ev(db, code)


def require_active_ev(db: Database, code: str) -> Row:
    ev = get_ev(db, code)
    require_active_row(ev, "ev", code)
    return ev


@mutation
def add_charger(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    connector: str,
    max_power_w: int,
    *,
    bays: int = 1,
    peak_cap_w: int = 0,
) -> Row:
    code = v.require_code(code, "charger code")
    plant = resolve_plant_code(db, plant_code)
    power = require_power_w(max_power_w, "max power w", 1)
    cap = require_power_w(peak_cap_w, "peak cap w")
    create_coded(
        db,
        actor,
        "efleet_chargers",
        "efleet_charger",
        "charger",
        {
            "code": code,
            "plant_code": str(plant["code"]),
            "name": v.require_text(name, "name"),
            "connector": v.require_choice(connector, CONNECTORS, "connector"),
            "max_power_w": power,
            "bays": require_count(bays, "bays", 1, 100),
            "peak_cap_w": cap,
            "status": "draft",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_charger(db, code)


def get_charger(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CHARGER_SELECT, code, "charger")


def list_chargers(
    db: Database,
    status: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CHARGER_STATUSES)
    return list_select(
        db,
        _CHARGER_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.plant_code", plant_code or None),
    )


@mutation
def set_charger_status(db: Database, actor: str, code: str, status: str) -> Row:
    charger = get_charger(db, code)
    move_status(
        db,
        actor,
        "efleet_chargers",
        "efleet_charger",
        "charger",
        charger,
        status,
        _TRANSITIONS,
    )
    return get_charger(db, code)


def require_active_charger(db: Database, code: str) -> Row:
    charger = get_charger(db, code)
    require_active_row(charger, "charger", code)
    return charger


def effective_power_w(ev: Row, charger: Row) -> int:
    """Charge power both sides allow: the lower limit governs."""
    return min(int(ev["max_charge_w"]), int(charger["max_power_w"]))


def compatibility(db: Database, ev_code: str, charger_code: str) -> Row:
    """Whether an EV can charge here, and at what power."""
    ev = get_ev(db, ev_code)
    charger = get_charger(db, charger_code)
    same = str(ev["connector"]) == str(charger["connector"])
    return {
        "ev_code": str(ev["code"]),
        "charger_code": str(charger["code"]),
        "ev_connector": str(ev["connector"]),
        "charger_connector": str(charger["connector"]),
        "compatible": same,
        "effective_power_w": effective_power_w(ev, charger) if same else 0,
        "reason": "connector match" if same else "connector mismatch",
    }
