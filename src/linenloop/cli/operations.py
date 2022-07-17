"""Stock, delivery and wash command groups: the physical route work."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import route_execution, routes
from linenloop.cli.common import (
    actor_from,
    add_group,
    add_leaf,
    parse_quantities,
    register_code_verbs,
    register_status_verbs,
    show_leaf,
)
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    cancel_delivery,
    complete_delivery,
    dispatch_delivery,
    get_delivery,
    list_deliveries,
    list_delivery_lines,
    pick_delivery,
    plan_delivery,
)
from linenloop.inventory import (
    adjust_stock,
    list_movements,
    move_stock,
    receive_stock,
    stock_summary,
)
from linenloop.laundry import (
    add_batch_line,
    advance_batch,
    create_batch,
    fail_batch,
    get_batch,
    list_batch_lines,
    list_batches,
)
from linenloop.route_optimisation import optimise_route_windows
from linenloop.route_planning import optimise_route
from linenloop.vehicles import add_vehicle, get_vehicle, list_vehicles, set_vehicle_status

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _delivery_complete(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return complete_delivery(
        db,
        actor_from(args),
        args.code,
        delivered=parse_quantities(args.delivered, "delivered"),
        collected=parse_quantities(args.collected, "collected"),
        damaged=parse_quantities(args.damaged, "damaged"),
    ), 0


def register(groups: SubParsers) -> None:
    stock = add_group(groups, "stock", "stock pools and movements")
    p = add_leaf(
        stock,
        "receive",
        "receive new stock into the plant",
        lambda db, a: (receive_stock(db, actor_from(a), a.item, a.quantity, a.reason, a.plant), 0),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--reason", default="purchase")
    p.add_argument("--plant", help="receiving plant code")
    p = add_leaf(
        stock,
        "move",
        "move stock between pools",
        lambda db, a: (
            move_stock(
                db,
                actor_from(a),
                a.item,
                a.source,
                a.target,
                a.quantity,
                a.customer,
                a.reason,
                a.plant,
            ),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--to", dest="target", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="move")
    p.add_argument("--plant", help="plant whose pools move")
    p = add_leaf(
        stock,
        "adjust",
        "correct a pool after a count",
        lambda db, a: (
            adjust_stock(
                db, actor_from(a), a.item, a.location, a.delta, a.customer, a.reason, a.plant
            ),
            0,
        ),
    )
    p.add_argument("--item", required=True)
    p.add_argument("--location", required=True)
    p.add_argument("--delta", type=int, required=True)
    p.add_argument("--customer")
    p.add_argument("--reason", default="stocktake")
    p.add_argument("--plant", help="plant whose pool is corrected")
    p = add_leaf(
        stock, "summary", "stock totals by pool", lambda db, a: (stock_summary(db, a.item), 0)
    )
    p.add_argument("--item")
    p = add_leaf(
        stock,
        "movements",
        "recent stock movements",
        lambda db, a: (list_movements(db, a.item, a.limit), 0),
    )
    p.add_argument("--item")
    p.add_argument("--limit", type=int, default=100)

    delivery = add_group(groups, "delivery", "deliveries and collections")
    p = add_leaf(
        delivery,
        "plan",
        "plan a delivery",
        lambda db, a: (
            plan_delivery(
                db,
                actor_from(a),
                a.code,
                a.contract,
                a.on,
                a.route,
                a.driver,
                a.allow_off_day,
                plant_code=a.plant,
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--contract", required=True)
    p.add_argument("--on", required=True, help="scheduled date YYYY-MM-DD")
    p.add_argument("--route", default="")
    p.add_argument("--driver", default="")
    p.add_argument("--allow-off-day", action="store_true")
    p.add_argument("--plant", help="serving plant (default: the contract plant)")
    p = add_leaf(
        delivery,
        "line",
        "add a deliver/collect line",
        lambda db, a: (add_delivery_line(db, actor_from(a), a.code, a.item, a.kind, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--kind", required=True, choices=("deliver", "collect"))
    p.add_argument("--quantity", type=int, required=True)
    p = add_leaf(
        delivery,
        "list",
        "list deliveries",
        lambda db, a: (list_deliveries(db, a.status, a.contract, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--contract")
    p.add_argument("--limit", type=int, default=500)
    show_leaf(delivery, "delivery", get_delivery)
    p = add_leaf(
        delivery, "lines", "list delivery lines", lambda db, a: (list_delivery_lines(db, a.code), 0)
    )
    p.add_argument("code")
    register_code_verbs(
        delivery,
        "delivery",
        (("pick", pick_delivery), ("dispatch", dispatch_delivery), ("cancel", cancel_delivery)),
    )
    p = add_leaf(delivery, "complete", "complete with actual quantities", _delivery_complete)
    p.add_argument("code")
    p.add_argument("--delivered", help="actuals as ITEM=qty,ITEM=qty")
    p.add_argument("--collected", help="actuals as ITEM=qty,ITEM=qty")
    p.add_argument("--damaged", help="damaged within collected, as ITEM=qty,ITEM=qty")

    wash = add_group(groups, "wash", "wash batches")
    p = add_leaf(
        wash,
        "create",
        "create a wash batch",
        lambda db, a: (
            create_batch(
                db,
                actor_from(a),
                a.code,
                a.program,
                a.capacity_grams,
                a.machine,
                plant_code=a.plant,
                machine_code=a.machine_code,
            ),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--program", required=True)
    p.add_argument("--capacity-grams", type=int, default=0)
    p.add_argument("--machine", default="", help="free-text label for unregistered equipment")
    p.add_argument("--plant", help="plant whose pools the batch moves")
    p.add_argument("--machine-code", help="registered machine; validates program/capacity")
    p = add_leaf(
        wash,
        "line",
        "add pieces to a queued batch",
        lambda db, a: (add_batch_line(db, actor_from(a), a.code, a.item, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p = add_leaf(
        wash,
        "list",
        "list wash batches",
        lambda db, a: (list_batches(db, a.status, a.program, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--program")
    p.add_argument("--limit", type=int, default=500)
    show_leaf(wash, "batch", get_batch)
    p = add_leaf(wash, "lines", "list batch lines", lambda db, a: (list_batch_lines(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        wash,
        "advance",
        "advance a batch one stage",
        lambda db, a: (advance_batch(db, actor_from(a), a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(
        wash,
        "fail",
        "fail a batch to repair",
        lambda db, a: (fail_batch(db, actor_from(a), a.code, a.reason), 0),
    )
    p.add_argument("code")
    p.add_argument("--reason", default="failed inspection")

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
