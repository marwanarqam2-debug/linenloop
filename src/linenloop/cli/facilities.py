"""Plant, transfer, repair and machine command groups.

These are the physical-plant surfaces: which buildings exist, stock moving
between them, the repair bench, and the machines that wash. Handlers stay
thin -- parse, call the domain, format -- like every other group module.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop.cli.common import (
    actor_from,
    add_group,
    add_leaf,
    parse_quantities,
    register_code_verbs,
    register_status_verbs,
)
from linenloop.db import Database
from linenloop.plants import (
    add_plant,
    get_plant,
    list_plants,
    plant_item_stock,
    plant_stock,
    set_default_plant,
    set_plant_status,
)
from linenloop.transfers import (
    add_transfer_line,
    cancel_transfer,
    create_transfer,
    dispatch_transfer,
    get_transfer,
    list_transfer_lines,
    list_transfers,
    open_transfers,
    receive_transfer,
    return_transfer,
    write_off_transfer_loss,
)

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _plant_add(db: Database, args: argparse.Namespace) -> tuple[Any, int]:
    return add_plant(
        db,
        actor_from(args),
        args.code,
        args.name,
        address=args.address,
        latitude=args.latitude,
        longitude=args.longitude,
        daily_capacity_grams=args.daily_capacity_grams,
        make_default=args.default,
    ), 0


def register(groups: SubParsers) -> None:
    plant = add_group(groups, "plant", "laundry plants and their stock pools")
    p = add_leaf(plant, "add", "add a plant", _plant_add)
    p.add_argument("--code", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--address", default="")
    p.add_argument("--latitude", type=float)
    p.add_argument("--longitude", type=float)
    p.add_argument("--daily-capacity-grams", type=int, default=0)
    p.add_argument("--default", action="store_true", help="make this the default plant")
    p = add_leaf(
        plant,
        "list",
        "list plants with stock totals",
        lambda db, a: (list_plants(db, a.status, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(plant, "show", "show one plant", lambda db, a: (get_plant(db, a.code), 0))
    p.add_argument("code")
    register_status_verbs(
        plant,
        "plant",
        (("activate", "active"), ("pause", "paused"), ("close", "closed")),
        set_plant_status,
    )
    p = add_leaf(
        plant,
        "set-default",
        "make a plant the default for new work",
        lambda db, a: (set_default_plant(db, actor_from(a), a.code), 0),
    )
    p.add_argument("code")
    p = add_leaf(
        plant,
        "stock",
        "pool totals per plant",
        lambda db, a: (plant_stock(db, a.code), 0),
    )
    p.add_argument("--code", help="limit to one plant")
    p = add_leaf(
        plant,
        "items",
        "item pools inside one plant",
        lambda db, a: (plant_item_stock(db, a.code), 0),
    )
    p.add_argument("code")
    _register_transfers(groups)


def _register_transfers(groups: SubParsers) -> None:
    transfer = add_group(groups, "transfer", "inter-plant stock transfers")
    p = add_leaf(
        transfer,
        "create",
        "plan a transfer between plants",
        lambda db, a: (
            create_transfer(db, actor_from(a), a.code, a.source, a.target, a.on, a.driver, a.notes),
            0,
        ),
    )
    p.add_argument("--code", required=True)
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--to", dest="target", required=True)
    p.add_argument("--on", help="scheduled date YYYY-MM-DD")
    p.add_argument("--driver", default="")
    p.add_argument("--notes", default="")
    p = add_leaf(
        transfer,
        "line",
        "add pieces to a planned transfer",
        lambda db, a: (add_transfer_line(db, actor_from(a), a.code, a.item, a.quantity), 0),
    )
    p.add_argument("code")
    p.add_argument("--item", required=True)
    p.add_argument("--quantity", type=int, required=True)
    p = add_leaf(
        transfer,
        "list",
        "list transfers",
        lambda db, a: (list_transfers(db, a.status, a.plant, a.limit), 0),
    )
    p.add_argument("--status")
    p.add_argument("--plant")
    p.add_argument("--limit", type=int, default=500)
    p = add_leaf(transfer, "show", "show one transfer", lambda db, a: (get_transfer(db, a.code), 0))
    p.add_argument("code")
    p = add_leaf(
        transfer, "lines", "list transfer lines", lambda db, a: (list_transfer_lines(db, a.code), 0)
    )
    p.add_argument("code")
    register_code_verbs(
        transfer,
        "transfer",
        (
            ("dispatch", dispatch_transfer),
            ("return", return_transfer),
            ("cancel", cancel_transfer),
        ),
    )

    def _receive(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        received = parse_quantities(a.received, "received") if a.received else None
        damaged = parse_quantities(a.damaged, "damaged")
        return receive_transfer(db, actor_from(a), a.code, received, damaged), 0

    p = add_leaf(transfer, "receive", "receive pieces (default: everything outstanding)", _receive)
    p.add_argument("code")
    p.add_argument("--received", help="quantities as ITEM=qty,ITEM=qty")
    p.add_argument("--damaged", help="damaged within the receipt, as ITEM=qty")
    p = add_leaf(
        transfer,
        "loss",
        "write off pieces lost in transit",
        lambda db, a: (
            write_off_transfer_loss(
                db, actor_from(a), a.code, parse_quantities(a.lost, "lost"), a.reason
            ),
            0,
        ),
    )
    p.add_argument("code")
    p.add_argument("--lost", required=True, help="quantities as ITEM=qty,ITEM=qty")
    p.add_argument("--reason", default="lost in transit")

    def _open(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = open_transfers(db, a.plant)
        return rows, 1 if rows else 0

    p = add_leaf(transfer, "open", "transfers still owing pieces", _open)
    p.add_argument("--plant")
