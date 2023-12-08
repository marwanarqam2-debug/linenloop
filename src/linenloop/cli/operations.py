"""Stock, delivery and wash command groups: the physical route work."""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop.cli import operations_fleet
from linenloop.cli.common import (
    actor_from,
    add_group,
    add_leaf,
    parse_quantities,
    register_code_verbs,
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

    operations_fleet.register(groups)
