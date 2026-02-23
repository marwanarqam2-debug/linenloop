"""Factory command group: plants, programmes, workers, garments.

Money flags are integer cents and ESD resistance integer ohms,
named so (``--weekly-rate-cents``, ``--resistance-ohms``), because
a charge or a verdict must be reproducible exactly from the
command line. Workers are codes, never names. Issue, paint-shop
validation, ESD testing, repairs, charge runs, audits and the
overview live in :mod:`linenloop.cli.factory_ops`, sharing this
group. Exit 1 is the negative answer there: overdue issues, a
failed ESD test, an unready plant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    factory_garments,
    factory_people,
    factory_plants,
    factory_programmes,
)
from linenloop.cli import common as c
from linenloop.cli.factory_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pl, pr, pe, ga = factory_plants, factory_programmes, factory_people, factory_garments


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "factory",
        "automotive and manufacturing workwear: paint-shop and ESD programmes",
    )
    c.register_table(
        group,
        {
            "plant-add": (
                "register a plant",
                call(pl.add_plant, "code", "name", "kind", actor=True),
                c.spec("code! name! kind!"),
            ),
            "plant-list": (
                "plants by status",
                call(pl.list_plants, "status", "limit"),
                c.spec("status @limit"),
            ),
            "line-add": (
                "add a production line (paint lines name their zone class)",
                call(
                    pl.add_line,
                    "code",
                    "plant",
                    "name",
                    "kind",
                    actor=True,
                    kw={"zone_class": "zone_class"},
                ),
                c.spec("code! plant! name! kind! zone-class:default=none"),
            ),
            "line-list": (
                "lines by plant and status",
                call(pl.list_lines, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "shift-add": (
                "add a shift (ends before starts is a night shift)",
                call(
                    pl.add_shift,
                    "code",
                    "plant",
                    "name",
                    "starts",
                    "ends",
                    actor=True,
                    kw={"headcount": "headcount"},
                ),
                c.spec("code! plant! name! starts! ends! headcount:int=0"),
            ),
            "shift-list": (
                "shifts by plant and status",
                call(pl.list_shifts, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "programme-add": (
                "define a workwear programme for one role at one plant",
                call(
                    pr.add_programme,
                    "code",
                    "plant",
                    "name",
                    "role",
                    "garment_kind",
                    actor=True,
                    kw={
                        "sets_per_worker": "sets",
                        "changes_per_week": "changes",
                        "weekly_rate_cents": "weekly_rate_cents",
                        "paint_class": "paint_class",
                        "requires_esd": "esd",
                        "esd_min_ohms": "esd_min_ohms",
                        "esd_max_ohms": "esd_max_ohms",
                        "esd_interval_days": "esd_interval_days",
                    },
                ),
                c.spec(
                    "code! plant! name! role! garment-kind!",
                    "sets:int=1 changes:int=1 weekly-rate-cents:int=0",
                    "paint-class:default=none esd:flag",
                    "esd-min-ohms:int=0 esd-max-ohms:int=0 esd-interval-days:int=0",
                ),
            ),
            "programme-item-add": (
                "itemise one garment item in a programme set",
                call(
                    pr.add_programme_item,
                    "programme",
                    "item_kind",
                    actor=True,
                    kw={"qty_per_set": "qty", "unit_rate_cents": "unit_rate_cents"},
                ),
                c.spec("programme! item-kind! qty:int=1 unit-rate-cents:int=0"),
            ),
            "programme-list": (
                "programmes by plant and status",
                call(pr.list_programmes, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "programme-status": (
                "activate or retire a programme",
                call(pr.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "worker-add": (
                "enrol a coded worker on a line and shift",
                call(
                    pe.add_worker,
                    "code",
                    "plant",
                    "role",
                    "size",
                    actor=True,
                    kw={"line_code": "line", "shift_code": "shift"},
                ),
                c.spec("code! plant! role! size! line:default= shift:default="),
            ),
            "worker-list": (
                "workers by plant and status",
                call(pe.list_workers, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "locker-add": (
                "add a locker in a plant zone",
                call(
                    pe.add_locker,
                    "code",
                    "plant",
                    "zone",
                    actor=True,
                    kw={"capacity": "capacity"},
                ),
                c.spec("code! plant! zone! capacity:int=1"),
            ),
            "locker-changeover": (
                "assign, release or swap a locker's garments",
                call(
                    pe.locker_changeover,
                    "locker",
                    "worker",
                    "kind",
                    "on",
                    actor=True,
                    kw={"garment_count": "garments"},
                ),
                c.spec("locker! worker! kind! on! garments:int=0"),
            ),
            "locker-list": (
                "lockers by plant and status",
                call(pe.list_lockers, "plant", "status", "limit"),
                c.spec("plant status @limit"),
            ),
            "garment-add": (
                "register a garment under its programme",
                call(
                    ga.add_garment,
                    "code",
                    "programme",
                    "size",
                    actor=True,
                    kw={
                        "garment_kind": "garment_kind",
                        "contamination_class": "contamination_class",
                        "esd_rated": "esd",
                        "max_washes": "max_washes",
                        "replacement_cents": "replacement_cents",
                    },
                ),
                c.spec(
                    "code! programme! size! garment-kind:default=",
                    "contamination-class:default=none esd:flag",
                    "max-washes:int=50 replacement-cents:int=0",
                ),
            ),
            "garment-list": (
                "garments by programme and status",
                call(ga.list_garments, "programme", "status", "limit"),
                c.spec("programme status @limit"),
            ),
            "garment-status": (
                "move a garment (stock, laundry, quarantine, repair, retire)",
                call(ga.set_garment_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
        },
    )
    register_ops(group)
