"""Rail depots, sleeper services and carriages.

A sleeper service runs a stated route from one depot on a stated
cycle; its carriages state their berths, and the sets a cycle must
exchange are exactly the active carriages' berths times the
service's sets per berth. Closing a depot or retiring a service
refuses over open cycles. Depot cycles themselves live in
:mod:`linenloop.maritime_cycles`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    change_status,
    create_row,
    get_row,
    require_cents,
    require_count,
    stamp,
)

DEPOT_SELECT = "SELECT x.* FROM maritime_rail_depots x"
SERVICE_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM maritime_sleeper_services x"
    " JOIN maritime_rail_depots d ON d.id = x.depot_id"
)
CARRIAGE_SELECT = (
    "SELECT x.*, s.code AS service_code FROM maritime_carriages x"
    " JOIN maritime_sleeper_services s ON s.id = x.service_id"
)
DEPOT_STATUSES = ("active", "closed")
SERVICE_STATUSES = ("active", "retired")
CARRIAGE_STATUSES = ("active", "maintenance", "retired")
_DEPOT_TRANSITIONS = {"active": ("closed",), "closed": ("active",)}
_SERVICE_TRANSITIONS = {"active": ("retired",), "retired": ()}
_CARRIAGE_TRANSITIONS = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}


@mutation
def add_depot(
    db: Database,
    actor: str,
    code: str,
    name: str,
    city: str,
    capacity_sets_per_day: int,
) -> Row:
    """Create a rail depot with its daily set capacity stated."""
    code = v.require_code(code, "depot code")
    create_row(
        db,
        actor,
        "maritime_rail_depots",
        "maritime_rail_depot",
        "depot",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "city": v.require_text(city, "city", 100),
            "capacity_sets_per_day": require_count(
                capacity_sets_per_day, "capacity sets per day", 1
            ),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "city": city},
    )
    return get_depot(db, code)


def get_depot(db: Database, code: str) -> Row:
    return get_row(db, DEPOT_SELECT, code, "depot")


def require_active_depot(db: Database, code: str) -> Row:
    depot = get_depot(db, code)
    if depot["status"] != "active":
        raise StateError(f"depot {code} is closed; new services need an active depot")
    return depot


@mutation
def add_sleeper_service(
    db: Database,
    actor: str,
    code: str,
    operator: str,
    depot_code: str,
    route_name: str,
    sets_per_berth: int,
    cycle_days: int,
    unit_price_cents: int,
    replacement_cents: int,
) -> Row:
    """Define a sleeper service exchanging sets at one depot."""
    code = v.require_code(code, "sleeper service code")
    depot = require_active_depot(db, depot_code)
    unit_price = require_cents(unit_price_cents, "unit price", minimum=1)
    replacement = require_cents(replacement_cents, "replacement price", minimum=1)
    if replacement < unit_price:
        raise ValidationError("replacement price must not be below the unit price")
    create_row(
        db,
        actor,
        "maritime_sleeper_services",
        "maritime_sleeper_service",
        "sleeper service",
        {
            "code": code,
            "operator": v.require_text(operator, "operator", 100),
            "depot_id": depot["id"],
            "route_name": v.require_text(route_name, "route name"),
            "sets_per_berth": require_count(sets_per_berth, "sets per berth", 1, 10),
            "cycle_days": require_count(cycle_days, "cycle days", 1, 90),
            "unit_price_cents": unit_price,
            "replacement_cents": replacement,
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "operator": operator, "depot": depot_code},
    )
    return get_sleeper_service(db, code)


def get_sleeper_service(db: Database, code: str) -> Row:
    return get_row(db, SERVICE_SELECT, code, "sleeper service")


def service_detail(db: Database, code: str) -> Row:
    service = get_sleeper_service(db, code)
    carriages = db.query(
        "SELECT code, carriage_number, berths, status FROM maritime_carriages"
        " WHERE service_id = ? ORDER BY carriage_number",
        (service["id"],),
    )
    active = [c for c in carriages if c["status"] == "active"]
    service["carriages"] = carriages
    service["active_carriages"] = len(active)
    service["active_berths"] = sum(int(c["berths"]) for c in active)
    service["sets_per_cycle"] = service["active_berths"] * int(service["sets_per_berth"])
    return service


@mutation
def add_carriage(
    db: Database,
    actor: str,
    code: str,
    service_code: str,
    carriage_number: str,
    berths: int,
) -> Row:
    """Add a carriage with its berth count to a sleeper service."""
    code = v.require_code(code, "carriage code")
    service = get_sleeper_service(db, service_code)
    if service["status"] != "active":
        raise StateError(f"sleeper service {service_code} is retired")
    number = v.require_text(carriage_number, "carriage number", 32)
    existing = db.query_one(
        "SELECT code FROM maritime_carriages WHERE service_id = ? AND carriage_number = ?",
        (service["id"], number),
    )
    if existing:
        raise ConflictError(
            f"service {service_code} already has carriage {number} ({existing['code']})"
        )
    create_row(
        db,
        actor,
        "maritime_carriages",
        "maritime_carriage",
        "carriage",
        {
            "code": code,
            "service_id": service["id"],
            "carriage_number": number,
            "berths": require_count(berths, "berths", 1, 500),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "service": service_code, "carriage_number": number},
    )
    return get_carriage(db, code)


def get_carriage(db: Database, code: str) -> Row:
    return get_row(db, CARRIAGE_SELECT, code, "carriage")


def depot_detail(db: Database, code: str) -> Row:
    depot = get_depot(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM maritime_sleeper_services"
        "   WHERE depot_id = ? AND status = 'active') AS active_services,"
        " (SELECT COUNT(*) FROM maritime_depot_cycles WHERE depot_id = ?"
        "   AND status IN ('planned', 'delivered', 'collected')) AS open_cycles",
        (depot["id"], depot["id"]),
    )
    if counts:
        depot.update(counts)
    return depot


@mutation
def set_rail_status(db: Database, actor: str, kind: str, code: str, status: str) -> Row:
    """Close/reopen a depot, retire a service, or move a carriage."""
    chosen = v.require_choice(kind, ("depot", "service", "carriage"), "kind")
    if chosen == "depot":
        depot = get_depot(db, code)
        target = v.require_choice(status, DEPOT_STATUSES, "status")
        if target == "closed":
            live = db.query_one(
                "SELECT COUNT(*) AS n FROM maritime_depot_cycles WHERE depot_id = ?"
                " AND status IN ('planned', 'delivered', 'collected')",
                (depot["id"],),
            )
            if live and int(live["n"]) > 0:
                raise ConflictError(f"depot {code} still holds {live['n']} open cycle(s)")
        change_status(
            db,
            actor,
            "maritime_rail_depots",
            "maritime_rail_depot",
            "depot",
            depot,
            code,
            target,
            _DEPOT_TRANSITIONS,
        )
        return get_depot(db, code)
    if chosen == "service":
        service = get_sleeper_service(db, code)
        target_s = v.require_choice(status, SERVICE_STATUSES, "status")
        if target_s == "retired":
            live_s = db.query_one(
                "SELECT COUNT(*) AS n FROM maritime_depot_cycles WHERE service_id = ?"
                " AND status IN ('planned', 'delivered', 'collected')",
                (service["id"],),
            )
            if live_s and int(live_s["n"]) > 0:
                raise ConflictError(
                    f"sleeper service {code} still holds {live_s['n']} open cycle(s)"
                )
        change_status(
            db,
            actor,
            "maritime_sleeper_services",
            "maritime_sleeper_service",
            "sleeper service",
            service,
            code,
            target_s,
            _SERVICE_TRANSITIONS,
        )
        return get_sleeper_service(db, code)
    carriage = get_carriage(db, code)
    target_c = v.require_choice(status, CARRIAGE_STATUSES, "status")
    change_status(
        db,
        actor,
        "maritime_carriages",
        "maritime_carriage",
        "carriage",
        carriage,
        code,
        target_c,
        _CARRIAGE_TRANSITIONS,
    )
    return get_carriage(db, code)


__all__ = [
    "CARRIAGE_SELECT",
    "CARRIAGE_STATUSES",
    "DEPOT_SELECT",
    "DEPOT_STATUSES",
    "SERVICE_SELECT",
    "SERVICE_STATUSES",
    "add_carriage",
    "add_depot",
    "add_sleeper_service",
    "depot_detail",
    "get_carriage",
    "get_depot",
    "get_sleeper_service",
    "require_active_depot",
    "service_detail",
    "set_rail_status",
]
