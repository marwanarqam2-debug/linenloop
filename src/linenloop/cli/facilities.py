"""Plant and transfer command groups: buildings and stock between them.

Handlers stay thin -- parse, call the domain, format -- and leaves
register through the compact spec helper in :mod:`linenloop.cli.common`.
"""

from __future__ import annotations

import argparse
from typing import TYPE_CHECKING, Any

from linenloop import plants, transfers
from linenloop.cli.common import (
    actor_from,
    add_group,
    defaulted,
    flag,
    integer,
    leaf,
    parse_quantities,
    register_code_verbs,
    register_status_verbs,
    required,
)
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers


def _plant_add(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
    return plants.add_plant(
        db,
        actor_from(a),
        a.code,
        a.name,
        address=a.address,
        latitude=a.latitude,
        longitude=a.longitude,
        daily_capacity_grams=a.daily_capacity_grams,
        make_default=a.default,
    ), 0


def _register_plants(groups: SubParsers) -> None:
    plant = add_group(groups, "plant", "laundry plants and their stock pools")
    leaf(
        plant,
        "add",
        "add a plant",
        _plant_add,
        required("--code"),
        required("--name"),
        defaulted("--address", ""),
        ("--latitude", {"type": float}),
        ("--longitude", {"type": float}),
        integer("--daily-capacity-grams", 0),
        flag("--default", "make this the default plant"),
    )
    leaf(
        plant,
        "list",
        "list plants with stock totals",
        lambda db, a: (plants.list_plants(db, a.status, a.limit), 0),
        "--status",
        integer("--limit", 500),
    )
    leaf(plant, "show", "show one plant", lambda db, a: (plants.get_plant(db, a.code), 0), "code")
    register_status_verbs(
        plant,
        "plant",
        (("activate", "active"), ("pause", "paused"), ("close", "closed")),
        plants.set_plant_status,
    )
    leaf(
        plant,
        "set-default",
        "make a plant the default for new work",
        lambda db, a: (plants.set_default_plant(db, actor_from(a), a.code), 0),
        "code",
    )
    leaf(
        plant,
        "stock",
        "pool totals per plant",
        lambda db, a: (plants.plant_stock(db, a.code), 0),
        ("--code", {"help": "limit to one plant"}),
    )
    leaf(
        plant,
        "items",
        "item pools inside one plant",
        lambda db, a: (plants.plant_item_stock(db, a.code), 0),
        "code",
    )


def _register_transfers(groups: SubParsers) -> None:
    transfer = add_group(groups, "transfer", "inter-plant stock transfers")
    leaf(
        transfer,
        "create",
        "plan a transfer between plants",
        lambda db, a: (
            transfers.create_transfer(
                db, actor_from(a), a.code, a.source, a.target, a.on, a.driver, a.notes
            ),
            0,
        ),
        required("--code"),
        (("--from",), {"dest": "source", "required": True}),
        (("--to",), {"dest": "target", "required": True}),
        ("--on", {"help": "scheduled date YYYY-MM-DD"}),
        defaulted("--driver", ""),
        defaulted("--notes", ""),
    )
    leaf(
        transfer,
        "line",
        "add pieces to a planned transfer",
        lambda db, a: (
            transfers.add_transfer_line(db, actor_from(a), a.code, a.item, a.quantity),
            0,
        ),
        "code",
        required("--item"),
        integer("--quantity"),
    )
    leaf(
        transfer,
        "list",
        "list transfers",
        lambda db, a: (transfers.list_transfers(db, a.status, a.plant, a.limit), 0),
        "--status",
        "--plant",
        integer("--limit", 500),
    )
    leaf(
        transfer,
        "show",
        "show one transfer",
        lambda db, a: (transfers.get_transfer(db, a.code), 0),
        "code",
    )
    leaf(
        transfer,
        "lines",
        "list transfer lines",
        lambda db, a: (transfers.list_transfer_lines(db, a.code), 0),
        "code",
    )
    register_code_verbs(
        transfer,
        "transfer",
        (
            ("dispatch", transfers.dispatch_transfer),
            ("return", transfers.return_transfer),
            ("cancel", transfers.cancel_transfer),
        ),
    )

    def receive(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        received = parse_quantities(a.received, "received") if a.received else None
        damaged = parse_quantities(a.damaged, "damaged")
        return transfers.receive_transfer(db, actor_from(a), a.code, received, damaged), 0

    leaf(
        transfer,
        "receive",
        "receive pieces (default: everything outstanding)",
        receive,
        "code",
        ("--received", {"help": "quantities as ITEM=qty,ITEM=qty"}),
        ("--damaged", {"help": "damaged within the receipt, as ITEM=qty"}),
    )
    leaf(
        transfer,
        "loss",
        "write off pieces lost in transit",
        lambda db, a: (
            transfers.write_off_transfer_loss(
                db, actor_from(a), a.code, parse_quantities(a.lost, "lost"), a.reason
            ),
            0,
        ),
        "code",
        ("--lost", {"required": True, "help": "quantities as ITEM=qty,ITEM=qty"}),
        defaulted("--reason", "lost in transit"),
    )

    def open_rows(db: Database, a: argparse.Namespace) -> tuple[Any, int]:
        rows = transfers.open_transfers(db, a.plant)
        return rows, 1 if rows else 0

    leaf(transfer, "open", "transfers still owing pieces", open_rows, "--plant")


def register(groups: SubParsers) -> None:
    _register_plants(groups)
    _register_transfers(groups)
