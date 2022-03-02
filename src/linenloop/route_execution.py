"""Route execution: load simulation, dispatch and stop completion.

Planning (creating routes and ordering stops) lives in
:mod:`linenloop.routes`; this module owns what happens once a route is
ready to run, including the capacity simulation that dispatch enforces.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database, Row, require_actor
from linenloop.deliveries import get_delivery
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.routes import get_route, list_stops, require_planned_route
from linenloop.validation import optional_text
from linenloop.vehicles import get_vehicle


def route_load(db: Database, route_code: str) -> dict[str, Any]:
    """Simulate the van load stop by stop against vehicle capacity."""
    route = get_route(db, route_code)
    stops = list_stops(db, route_code)
    load_grams = sum(int(stop["deliver_grams"]) for stop in stops)
    load_pieces = sum(int(stop["deliver_pieces"]) for stop in stops)
    peak_grams, peak_pieces = load_grams, load_pieces
    rows: list[dict[str, Any]] = []
    for stop in stops:
        load_grams += int(stop["collect_grams"]) - int(stop["deliver_grams"])
        load_pieces += int(stop["collect_pieces"]) - int(stop["deliver_pieces"])
        peak_grams = max(peak_grams, load_grams)
        peak_pieces = max(peak_pieces, load_pieces)
        rows.append(
            {
                "sequence": stop["sequence"],
                "delivery_code": stop["delivery_code"],
                "customer_code": stop["customer_code"],
                "site_code": stop["site_code"],
                "deliver_pieces": stop["deliver_pieces"],
                "collect_pieces": stop["collect_pieces"],
                "load_grams_after": load_grams,
                "load_pieces_after": load_pieces,
            }
        )
    capacity_grams = int(route["capacity_grams"])
    capacity_pieces = int(route["capacity_pieces"])
    return {
        "route_code": route_code,
        "vehicle_code": route["vehicle_code"],
        "capacity_grams": capacity_grams,
        "capacity_pieces": capacity_pieces,
        "peak_grams": peak_grams,
        "peak_pieces": peak_pieces,
        "over_capacity": peak_grams > capacity_grams or peak_pieces > capacity_pieces,
        "stops": rows,
    }


def dispatch_route(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, code)
        require_planned_route(route)
        vehicle = get_vehicle(db, str(route["vehicle_code"]))
        if vehicle["status"] != "active":
            raise StateError(f"vehicle {route['vehicle_code']} is {vehicle['status']}")
        stops = list_stops(db, code)
        if not stops:
            raise StateError(f"route {code} has no stops")
        not_picked = [s["delivery_code"] for s in stops if s["delivery_status"] != "picked"]
        if not_picked:
            raise StateError(
                f"deliveries not picked yet: {', '.join(not_picked)}; pick before dispatch"
            )
        load = route_load(db, code)
        if load["over_capacity"]:
            raise ConflictError(
                f"route {code} overloads {route['vehicle_code']}: peak"
                f" {load['peak_grams']}g/{load['peak_pieces']} pieces over capacity"
                f" {load['capacity_grams']}g/{load['capacity_pieces']} pieces"
            )
        db.execute("UPDATE routes SET status = 'dispatched' WHERE id = ?", (route["id"],))
        db.audit(actor, "route.dispatch", "route", int(route["id"]), {"stops": len(stops)})
    return get_route(db, code)


def complete_stop(
    db: Database,
    actor: str,
    route_code: str,
    delivery_code: str,
    skipped: bool = False,
    notes: str = "",
) -> Row:
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, route_code)
        if route["status"] != "dispatched":
            raise StateError(f"route {route_code} is {route['status']}, not dispatched")
        delivery = get_delivery(db, delivery_code)
        stop = db.query_one(
            "SELECT * FROM route_stops WHERE route_id = ? AND delivery_id = ?",
            (route["id"], delivery["id"]),
        )
        if stop is None:
            raise NotFoundError(f"delivery {delivery_code} is not a stop on {route_code}")
        if stop["status"] != "pending":
            raise StateError(f"stop {delivery_code} is already {stop['status']}")
        if skipped:
            if not notes.strip():
                raise ValidationError("skipping a stop needs a reason in notes")
            status = "skipped"
        else:
            if delivery["status"] != "delivered":
                raise StateError(
                    f"delivery {delivery_code} is {delivery['status']};"
                    " complete it before closing the stop"
                )
            status = "completed"
        db.execute(
            "UPDATE route_stops SET status = ?, notes = ? WHERE id = ?",
            (status, optional_text(notes, "notes"), stop["id"]),
        )
        db.audit(
            actor,
            "route.stop_complete",
            "route",
            int(route["id"]),
            {"delivery": delivery_code, "status": status},
        )
    return get_route(db, route_code)


def complete_route(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, code)
        if route["status"] != "dispatched":
            raise StateError(f"route {code} is {route['status']}, not dispatched")
        pending = db.query_one(
            "SELECT COUNT(*) AS n FROM route_stops WHERE route_id = ? AND status = 'pending'",
            (route["id"],),
        )
        if pending and int(pending["n"]) > 0:
            raise StateError(f"route {code} still has {pending['n']} pending stop(s)")
        db.execute("UPDATE routes SET status = 'completed' WHERE id = ?", (route["id"],))
        db.audit(actor, "route.complete", "route", int(route["id"]), {})
    return get_route(db, code)


def cancel_route(db: Database, actor: str, code: str) -> Row:
    actor = require_actor(actor)
    with db.write():
        route = get_route(db, code)
        require_planned_route(route)
        db.execute("UPDATE routes SET status = 'cancelled' WHERE id = ?", (route["id"],))
        db.audit(actor, "route.cancel", "route", int(route["id"]), {})
    return get_route(db, code)
