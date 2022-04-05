"""Plant, transfer, repair and machine command groups.

These are the physical-plant surfaces: which buildings exist, stock moving
between them, the repair bench, and the machines that wash. Handlers stay
thin -- parse, call the domain, format -- like every other group module.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop.cli.common import actor_from, add_group, add_leaf, register_status_verbs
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
