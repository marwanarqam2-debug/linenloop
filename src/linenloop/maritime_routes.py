"""Routes: itineraries with ordered legs between ports.

A route states origin, destination, distance and typical duration,
with ordered legs whose first port is the origin and whose last is
the destination -- an itinerary that starts somewhere other than
its stated origin is a data error, not a variant. Retiring a route
refuses while live voyages still sail it. The grouped fleet list
(vessels or routes) also lives here, beside both entities it reads.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    insert_child,
    list_rows,
    parse_legs,
    require_count,
    stamp,
)
from linenloop.maritime_ports import get_port, require_active_port
from linenloop.maritime_vessels import VESSEL_SELECT, VESSEL_STATUSES, vessel_detail

_ROUTE_SELECT = (
    "SELECT x.*, o.code AS origin_port_code, d.code AS destination_port_code"
    " FROM maritime_routes x"
    " JOIN maritime_ports o ON o.id = x.origin_port_id"
    " JOIN maritime_ports d ON d.id = x.destination_port_id"
)
ROUTE_STATUSES = ("active", "retired")
_ROUTE_TRANSITIONS = {"active": ("retired",), "retired": ()}


def list_fleet(
    db: Database,
    kind: str | None = None,
    code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    """Vessels or routes (``kind``), one by code or filtered by status."""
    chosen = v.require_choice(kind or "vessel", ("vessel", "route"), "kind")
    if chosen == "route":
        if code:
            return route_detail(db, code)
        cleaned_route = v.check_listing(limit, status, ROUTE_STATUSES)
        return list_rows(db, _ROUTE_SELECT, "x.code", limit, ("x.status", cleaned_route))
    if code:
        return vessel_detail(db, code)
    cleaned = v.check_listing(limit, status, VESSEL_STATUSES)
    return list_rows(db, VESSEL_SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def add_route(
    db: Database,
    actor: str,
    code: str,
    name: str,
    origin_port_code: str,
    destination_port_code: str,
    distance_nm: int,
    typical_minutes: int,
    legs: str | None = None,
) -> Row:
    """Create a route, optionally with ordered ``PORT:dwell`` legs."""
    code = v.require_code(code, "route code")
    origin = require_active_port(db, origin_port_code)
    destination = require_active_port(db, destination_port_code)
    if origin["id"] == destination["id"]:
        raise ValidationError("route origin and destination must differ")
    parsed_legs = parse_legs(legs) if legs else []
    if parsed_legs:
        if parsed_legs[0][0] != str(origin["code"]):
            raise ValidationError(
                f"first leg port {parsed_legs[0][0]} is not the origin {origin['code']}"
            )
        if parsed_legs[-1][0] != str(destination["code"]):
            raise ValidationError(
                f"last leg port {parsed_legs[-1][0]} is not the destination {destination['code']}"
            )
    route_id = create_row(
        db,
        actor,
        "maritime_routes",
        "maritime_route",
        "route",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "origin_port_id": origin["id"],
            "destination_port_id": destination["id"],
            "distance_nm": require_count(distance_nm, "distance nautical miles", 1),
            "typical_minutes": require_count(typical_minutes, "typical minutes", 1),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "origin": origin_port_code, "destination": destination_port_code},
    )
    for sequence, (port_code, dwell) in enumerate(parsed_legs, start=1):
        port = get_port(db, port_code)
        insert_child(
            db,
            "maritime_route_legs",
            {
                "route_id": route_id,
                "sequence": sequence,
                "port_id": port["id"],
                "dwell_minutes": dwell,
            },
        )
    return route_detail(db, code)


@mutation
def add_route_leg(
    db: Database, actor: str, route_code: str, port_code: str, dwell_minutes: int
) -> Row:
    """Append one leg to a route with no legs past its destination yet."""
    route = get_route(db, route_code)
    if route["status"] != "active":
        raise StateError(f"route {route_code} is retired; legs cannot be added")
    port = require_active_port(db, port_code)
    existing = route_legs(db, route_code)
    if any(int(leg["port_id"]) == int(port["id"]) for leg in existing):
        raise ConflictError(f"route {route_code} already calls at {port_code}")
    if existing and int(existing[-1]["port_id"]) == int(route["destination_port_id"]):
        raise ConflictError(f"route {route_code} already ends at its destination")
    if not existing and int(port["id"]) != int(route["origin_port_id"]):
        raise ValidationError("the first leg of a route must be its origin port")
    dwell = require_count(dwell_minutes, "dwell minutes", 0, 1440 * 7)
    insert_child(
        db,
        "maritime_route_legs",
        {
            "route_id": route["id"],
            "sequence": len(existing) + 1,
            "port_id": port["id"],
            "dwell_minutes": dwell,
        },
    )
    audit(
        db,
        actor,
        "maritime_route.leg_add",
        "maritime_route",
        int(route["id"]),
        {"code": route_code, "port": port_code, "sequence": len(existing) + 1},
    )
    return route_detail(db, route_code)


def get_route(db: Database, code: str) -> Row:
    return get_row(db, _ROUTE_SELECT, code, "route")


def route_legs(db: Database, route_code: str) -> list[Row]:
    route = get_route(db, route_code)
    return db.query(
        "SELECT l.*, p.code AS port_code FROM maritime_route_legs l"
        " JOIN maritime_ports p ON p.id = l.port_id"
        " WHERE l.route_id = ? ORDER BY l.sequence",
        (route["id"],),
    )


def route_detail(db: Database, code: str) -> Row:
    route = get_route(db, code)
    legs = route_legs(db, code)
    route["legs"] = legs
    route["leg_count"] = len(legs)
    route["total_dwell_minutes"] = sum(int(leg["dwell_minutes"]) for leg in legs)
    route["complete"] = bool(legs) and int(legs[-1]["port_id"]) == int(route["destination_port_id"])
    return route


@mutation
def retire_route(db: Database, actor: str, code: str) -> Row:
    route = get_route(db, code)
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM maritime_voyages WHERE route_id = ?"
        " AND status IN ('planned', 'sailing')",
        (route["id"],),
    )
    if live and int(live["n"]) > 0:
        raise ConflictError(f"route {code} still holds {live['n']} live voyage(s)")
    change_status(
        db,
        actor,
        "maritime_routes",
        "maritime_route",
        "route",
        route,
        code,
        "retired",
        _ROUTE_TRANSITIONS,
    )
    return get_route(db, code)


def require_active_route(db: Database, code: str) -> Row:
    route = get_route(db, code)
    if route["status"] != "active":
        raise StateError(f"route {code} is retired; new voyages need an active route")
    return route


__all__ = [
    "ROUTE_STATUSES",
    "add_route",
    "add_route_leg",
    "get_route",
    "list_fleet",
    "require_active_route",
    "retire_route",
    "route_detail",
    "route_legs",
]
