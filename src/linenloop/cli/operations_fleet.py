"""Vehicle and route command groups, split from cli.operations at the
seam between plant-floor work (stock, delivery, wash) and fleet work."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import route_execution, routes
from linenloop.cli.common import (
    actor_from,
    add_group,
    add_leaf,
    register_code_verbs,
    register_status_verbs,
    show_leaf,
)
from linenloop.db import Database
from linenloop.route_optimisation import optimise_route_windows
from linenloop.route_planning import optimise_route
from linenloop.vehicles import add_vehicle, get_vehicle, list_vehicles, set_vehicle_status

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def register(groups: SubParsers) -> None:
    vehicle = add_group(groups, "vehicle", "vans that run routes")
    p = add_leaf(
        vehicle,
        "add",
        "add a vehicle",
        lambda db, a: (
            add_vehicle(
                db,
                actor_from(a),
                a.code,
                a.name,
                a.capacity_grams,
                a.capacity_pieces,
                a.registration,
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--capacity-grams", type=int, required=True)
    p.add_argument("--capacity-pieces", type=int, required=True)
    p.add_argument("--registration", default="")
    p = add_leaf(
        vehicle,
        "list",
        "list vehicles",
        lambda db, a: (list_vehicles(db, a.status, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    show_leaf(vehicle, "vehicle", get_vehicle)
    register_status_verbs(
        vehicle,
        "vehicle",
        (("activate", "active"), ("maintenance", "maintenance"), ("retire", "retired")),
        set_vehicle_status,
    )

    route = add_group(groups, "route", "delivery routes and stops")
    p = add_leaf(
        route,
        "create",
        "create a route for a day and vehicle",
        lambda db, a: (
            routes.create_route(
                db,
                actor_from(a),
                a.code,
                a.name,
                a.on,
                a.vehicle,
                a.driver,
                depot_latitude=a.depot_latitude,
                depot_longitude=a.depot_longitude,
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--on", required=True, help="scheduled date YYYY-MM-DD")
    p.add_argument("--vehicle", required=True)
    p.add_argument("--driver", default="")
    p.add_argument("--depot-latitude", type=float)
    p.add_argument("--depot-longitude", type=float)
    p = add_leaf(
        route,
        "list",
        "list routes",
        lambda db, a: (routes.list_routes(db, a.status, a.on, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--on")
    p.add_argument("--limit", type=int, default=500)
    show_leaf(route, "route", routes.get_route)
    p = add_leaf(
        route,
        "stops",
        "list stops in visit order",
        lambda db, a: (routes.list_stops(db, a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(
        route,
        "add-stop",
        "add a delivery as a stop",
        lambda db, a: (routes.add_stop(db, actor_from(a), a.code, a.delivery, a.sequence), 0),
    )
    p.add_argument("code")
    p.add_argument("--delivery", required=True)
    p.add_argument("--sequence", type=int, help="insert position; default appends")
    p = add_leaf(
        route,
        "remove-stop",
        "remove a stop",
        lambda db, a: (routes.remove_stop(db, actor_from(a), a.code, a.delivery), 0),
    )
    p.add_argument("code")
    p.add_argument("--delivery", required=True)
    p = add_leaf(
        route,
        "reorder",
        "set the full stop order as D-1,D-2,D-3",
        lambda db, a: (
            routes.reorder_stops(
                db, actor_from(a), a.code, [c.strip() for c in a.order.split(",") if c.strip()]
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--order", required=True)
    p = add_leaf(
        route,
        "optimise",
        "order stops by nearest neighbour from the depot",
        lambda db, a: (optimise_route(db, actor_from(a), a.code, apply=not a.preview), 0),
    )
    p.add_argument("code")
    p.add_argument("--preview", action="store_true", help="show the order without saving it")
    p = add_leaf(
        route,
        "optimise-windows",
        "order stops with time windows, vehicle limits and 2-opt",
        lambda db, a: (
            optimise_route_windows(
                db,
                actor_from(a),
                a.code,
                apply=not a.preview,
                start_minutes=a.start_minutes,
                speed_kmh=a.speed_kmh,
                max_route_minutes=a.max_route_minutes,
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--preview", action="store_true", help="show the order without saving it")
    p.add_argument("--start-minutes", type=int, default=360)
    p.add_argument("--speed-kmh", type=float, default=40.0)
    p.add_argument("--max-route-minutes", type=int, default=0)

    def _route_load(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        load = route_execution.route_load(db, a.code)
        return load, 1 if load["over_capacity"] else 0

    p = add_leaf(route, "load", "simulate the van load against capacity", _route_load)
    p.add_argument("code")
    register_code_verbs(
        route,
        "route",
        (
            ("dispatch", route_execution.dispatch_route),
            ("complete", route_execution.complete_route),
            ("cancel", route_execution.cancel_route),
        ),
    )
    p = add_leaf(
        route,
        "complete-stop",
        "close a stop after its delivery completes",
        lambda db, a: (
            route_execution.complete_stop(db, actor_from(a), a.code, a.delivery, a.skip, a.notes),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--delivery", required=True)
    p.add_argument("--skip", action="store_true")
    p.add_argument("--notes", default="")
