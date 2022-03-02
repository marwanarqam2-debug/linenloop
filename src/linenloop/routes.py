"""Routes: one vehicle, one day, an ordered list of delivery stops.

A route groups deliveries scheduled for the same day onto one vehicle in
visit order. Capacity is checked by simulating the load: the van leaves
with every clean piece for the route, unloads deliveries and loads
collections at each stop, so the peak load may be mid-route rather than
at departure. Both grams and pieces are checked, because linen cubes out
before it weighs out. Dispatch refuses an overloaded route.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.validation import (
    optional_text,
    parse_date,
    require_choice,
    require_code,
    require_coordinate,
    require_int,
    require_text,
)
from linenloop.vehicles import require_active_vehicle

ROUTE_STATUSES = ("planned", "dispatched", "completed", "cancelled")
STOP_STATUSES = ("pending", "completed", "skipped")


def create_route(
    db: Database,
    actor: str,
    code: str,
    name: str,
    scheduled_on: str,
    vehicle_code: str,
    driver: str = "",
    depot_latitude: float | None = None,
    depot_longitude: float | None = None,
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "route code")
    day = parse_date(scheduled_on, "scheduled date")
    if (depot_latitude is None) != (depot_longitude is None):
        raise ValidationError("depot coordinates need both latitude and longitude, or neither")
    lat = (
        require_coordinate(depot_latitude, "depot latitude", -90.0, 90.0)
        if depot_latitude is not None
        else None
    )
    lon = (
        require_coordinate(depot_longitude, "depot longitude", -180.0, 180.0)
        if depot_longitude is not None
        else None
    )
    with db.write():
        vehicle = require_active_vehicle(db, vehicle_code)
        if db.query_one("SELECT id FROM routes WHERE code = ?", (code,)):
            raise ConflictError(f"route code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO routes (code, name, scheduled_on, vehicle_id, driver,"
            " depot_latitude, depot_longitude, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                require_text(name, "name"),
                day.isoformat(),
                vehicle["id"],
                optional_text(driver, "driver", 100),
                lat,
                lon,
                utc_now(),
            ),
        )
        route_id = int(cursor.lastrowid or 0)
        db.audit(actor, "route.create", "route", route_id, {"code": code, "vehicle": vehicle_code})
    return get_route(db, code)


def get_route(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT r.*, v.code AS vehicle_code, v.capacity_grams, v.capacity_pieces,"
        " COUNT(rs.id) AS stops FROM routes r"
        " JOIN vehicles v ON v.id = r.vehicle_id"
        " LEFT JOIN route_stops rs ON rs.route_id = r.id"
        " WHERE r.code = ? GROUP BY r.id",
        (require_code(code, "route code"),),
    )
    if row is None:
        raise NotFoundError(f"no such route: {code}")
    return row


def list_routes(
    db: Database, status: str | None = None, scheduled_on: str | None = None, limit: int = 500
) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, ROUTE_STATUSES, "status")
    return db.query(
        "SELECT r.*, v.code AS vehicle_code, COUNT(rs.id) AS stops FROM routes r"
        " JOIN vehicles v ON v.id = r.vehicle_id"
        " LEFT JOIN route_stops rs ON rs.route_id = r.id"
        " WHERE (? IS NULL OR r.status = ?) AND (? IS NULL OR r.scheduled_on = ?)"
        " GROUP BY r.id ORDER BY r.scheduled_on, r.code LIMIT ?",
        (status, status, scheduled_on, scheduled_on, limit),
    )


def require_planned_route(route: Row) -> None:
    if route["status"] != "planned":
        raise StateError(f"route {route['code']} is {route['status']}; stops change while planned")


def _renumber(db: Database, route_id: int, ordered_delivery_ids: list[int]) -> None:
    # Two passes through negative sequences so the unique constraint on
    # (route_id, sequence) never sees a transient collision mid-reorder.
    for index, delivery_id in enumerate(ordered_delivery_ids, start=1):
        db.execute(
            "UPDATE route_stops SET sequence = ? WHERE route_id = ? AND delivery_id = ?",
            (-index, route_id, delivery_id),
        )
    for index, delivery_id in enumerate(ordered_delivery_ids, start=1):
        db.execute(
            "UPDATE route_stops SET sequence = ? WHERE route_id = ? AND delivery_id = ?",
            (index, route_id, delivery_id),
        )


def _stop_delivery_ids(db: Database, route_id: int) -> list[int]:
    return [
        int(row["delivery_id"])
        for row in db.query(
            "SELECT delivery_id FROM route_stops WHERE route_id = ? ORDER BY sequence",
            (route_id,),
        )
    ]


def add_stop(
    db: Database, actor: str, route_code: str, delivery_code: str, sequence: int | None = None
) -> Row:
    """Add a delivery as a stop, inserting at ``sequence`` or appending."""
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, route_code)
        require_planned_route(route)
        delivery = get_delivery(db, delivery_code)
        if str(delivery["scheduled_on"]) != str(route["scheduled_on"]):
            raise ValidationError(
                f"delivery {delivery_code} is scheduled {delivery['scheduled_on']},"
                f" route {route_code} runs {route['scheduled_on']}"
            )
        if delivery["status"] not in ("planned", "picked"):
            raise StateError(
                f"delivery {delivery_code} is {delivery['status']}; it cannot join a route"
            )
        existing = db.query_one(
            "SELECT r.code AS route_code FROM route_stops rs"
            " JOIN routes r ON r.id = rs.route_id WHERE rs.delivery_id = ?",
            (delivery["id"],),
        )
        if existing:
            raise ConflictError(
                f"delivery {delivery_code} is already on route {existing['route_code']}"
            )
        ordered = _stop_delivery_ids(db, int(route["id"]))
        position = len(ordered) + 1 if sequence is None else sequence
        require_int(position, "sequence", 1, len(ordered) + 1)
        ordered.insert(position - 1, int(delivery["id"]))
        db.execute(
            "INSERT INTO route_stops (route_id, delivery_id, sequence) VALUES (?, ?, ?)",
            (route["id"], delivery["id"], -position),
        )
        _renumber(db, int(route["id"]), ordered)
        db.audit(
            actor,
            "route.stop_add",
            "route",
            int(route["id"]),
            {"delivery": delivery_code, "sequence": position},
        )
    return get_route(db, route_code)


def remove_stop(db: Database, actor: str, route_code: str, delivery_code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, route_code)
        require_planned_route(route)
        delivery = get_delivery(db, delivery_code)
        cursor = db.execute(
            "DELETE FROM route_stops WHERE route_id = ? AND delivery_id = ?",
            (route["id"], delivery["id"]),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(f"delivery {delivery_code} is not a stop on {route_code}")
        _renumber(db, int(route["id"]), _stop_delivery_ids(db, int(route["id"])))
        db.audit(actor, "route.stop_remove", "route", int(route["id"]), {"delivery": delivery_code})
    return get_route(db, route_code)


def reorder_stops(db: Database, actor: str, route_code: str, delivery_codes: list[str]) -> Row:
    """Set the full visit order; the list must be exactly the current stops."""
    actor = require_actor(actor)
    if len(set(delivery_codes)) != len(delivery_codes):
        raise ValidationError("stop order names a delivery twice")
    with db.write():
        route = get_route(db, route_code)
        require_planned_route(route)
        current = _stop_delivery_ids(db, int(route["id"]))
        requested = [int(get_delivery(db, code)["id"]) for code in delivery_codes]
        if sorted(requested) != sorted(current):
            raise ValidationError(
                "stop order must name exactly the route's current stops; add or remove stops first"
            )
        _renumber(db, int(route["id"]), requested)
        db.audit(actor, "route.reorder", "route", int(route["id"]), {"stops": delivery_codes})
    return get_route(db, route_code)


def list_stops(db: Database, route_code: str) -> list[Row]:
    route = get_route(db, route_code)
    return db.query(
        "SELECT rs.sequence, rs.status, rs.notes, d.code AS delivery_code,"
        " d.status AS delivery_status, cu.code AS customer_code,"
        " s.code AS site_code, s.name AS site_name, s.latitude, s.longitude,"
        " s.window_start, s.window_end,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'deliver' THEN dl.quantity_planned END), 0)"
        "   AS deliver_pieces,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'collect' THEN dl.quantity_planned END), 0)"
        "   AS collect_pieces,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'deliver'"
        "   THEN dl.quantity_planned * i.weight_grams END), 0) AS deliver_grams,"
        " COALESCE(SUM(CASE WHEN dl.kind = 'collect'"
        "   THEN dl.quantity_planned * i.weight_grams END), 0) AS collect_grams"
        " FROM route_stops rs"
        " JOIN deliveries d ON d.id = rs.delivery_id"
        " JOIN contracts c ON c.id = d.contract_id"
        " JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN customer_sites s ON s.id = c.site_id"
        " LEFT JOIN delivery_lines dl ON dl.delivery_id = d.id"
        " LEFT JOIN items i ON i.id = dl.item_id"
        " WHERE rs.route_id = ? GROUP BY rs.id ORDER BY rs.sequence",
        (route["id"],),
    )
