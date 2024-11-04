"""Vessels: the fleet, its classes, berths and crew.

A vessel states its class (which selects its ship linen programme),
its berths and crew (which bound every passenger and set count
downstream) and its home port. Retiring or laying up a vessel
refuses while it is sailing or in port, and retiring refuses over
planned voyages, so live work never loses the ship it belongs to.
Routes and itineraries live in :mod:`linenloop.maritime_routes`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.maritime_common import (
    VESSEL_CLASSES,
    change_status,
    create_row,
    get_row,
    require_count,
    stamp,
)
from linenloop.maritime_ports import require_active_port

VESSEL_SELECT = (
    "SELECT x.*, p.code AS home_port_code FROM maritime_vessels x"
    " JOIN maritime_ports p ON p.id = x.home_port_id"
)
VESSEL_STATUSES = ("active", "laid_up", "retired")
_VESSEL_TRANSITIONS = {
    "active": ("laid_up", "retired"),
    "laid_up": ("active", "retired"),
    "retired": (),
}


@mutation
def add_vessel(
    db: Database,
    actor: str,
    code: str,
    name: str,
    vessel_class: str,
    operator: str,
    home_port_code: str,
    berths: int,
    crew: int,
    gross_tonnage: int,
) -> Row:
    """Create a vessel; berths and crew bound all later set counts."""
    code = v.require_code(code, "vessel code")
    home_port = require_active_port(db, home_port_code)
    create_row(
        db,
        actor,
        "maritime_vessels",
        "maritime_vessel",
        "vessel",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "vessel_class": v.require_choice(vessel_class, VESSEL_CLASSES, "vessel class"),
            "operator": v.require_text(operator, "operator"),
            "home_port_id": home_port["id"],
            "berths": require_count(berths, "berths", 1, 100000),
            "crew": require_count(crew, "crew", 0, 100000),
            "gross_tonnage": require_count(gross_tonnage, "gross tonnage", 1),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "vessel_class": vessel_class, "home_port": home_port_code},
    )
    return get_vessel(db, code)


def get_vessel(db: Database, code: str) -> Row:
    return get_row(db, VESSEL_SELECT, code, "vessel")


def vessel_detail(db: Database, code: str) -> Row:
    vessel = get_vessel(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM maritime_voyages WHERE vessel_id = ?"
        "   AND status IN ('planned', 'sailing')) AS live_voyages,"
        " (SELECT COUNT(*) FROM maritime_port_calls WHERE vessel_id = ?"
        "   AND status IN ('planned', 'confirmed', 'in_port')) AS live_calls,"
        " (SELECT COUNT(*) FROM maritime_port_calls WHERE vessel_id = ?"
        "   AND status = 'departed') AS departed_calls",
        (vessel["id"], vessel["id"], vessel["id"]),
    )
    if counts:
        vessel.update(counts)
    return vessel


@mutation
def set_vessel_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Lay up, reactivate or retire a vessel, guarding live work."""
    vessel = get_vessel(db, code)
    target = v.require_choice(status, VESSEL_STATUSES, "status")
    if target in ("laid_up", "retired"):
        live = db.query_one(
            "SELECT"
            " (SELECT COUNT(*) FROM maritime_voyages WHERE vessel_id = ?"
            "   AND status = 'sailing') AS sailing,"
            " (SELECT COUNT(*) FROM maritime_port_calls WHERE vessel_id = ?"
            "   AND status = 'in_port') AS in_port,"
            " (SELECT COUNT(*) FROM maritime_voyages WHERE vessel_id = ?"
            "   AND status = 'planned') AS planned_voyages",
            (vessel["id"], vessel["id"], vessel["id"]),
        )
        if live and (int(live["sailing"]) or int(live["in_port"])):
            raise ConflictError(
                f"vessel {code} is sailing or in port; it cannot become {target} yet"
            )
        if target == "retired" and live and int(live["planned_voyages"]):
            raise ConflictError(
                f"vessel {code} still holds {live['planned_voyages']} planned voyage(s)"
            )
    change_status(
        db,
        actor,
        "maritime_vessels",
        "maritime_vessel",
        "vessel",
        vessel,
        code,
        target,
        _VESSEL_TRANSITIONS,
    )
    return get_vessel(db, code)


def require_sailable_vessel(db: Database, code: str) -> Row:
    vessel = get_vessel(db, code)
    if vessel["status"] != "active":
        raise StateError(f"vessel {code} is {vessel['status']}; new calls need an active vessel")
    return vessel


__all__ = [
    "VESSEL_SELECT",
    "VESSEL_STATUSES",
    "add_vessel",
    "get_vessel",
    "require_sailable_vessel",
    "set_vessel_status",
    "vessel_detail",
]
