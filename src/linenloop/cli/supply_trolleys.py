"""Trolley-fleet leaves for the supply-chain group.

Exit-1 negative: ``trolley-overdue`` with rows.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import trolley_maintenance, trolley_reports, trolleys
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG


def _trolley_add(db: Database, a: Args) -> Result:
    return trolleys.add_trolley(
        db,
        c.actor_from(a),
        a.code,
        a.kind,
        a.home_plant,
        a.name,
        a.capacity_pieces,
        a.capacity_grams,
        parse_cents(a.purchase_cost, "purchase cost"),
        a.acquired_on,
        a.useful_life_months,
        a.service_interval_days,
    ), 0


def _trolley_move(db: Database, a: Args) -> Result:
    return trolleys.move_trolley(
        db,
        c.actor_from(a),
        a.code,
        a.to_kind,
        a.at,
        a.load_pieces,
        a.load_grams,
        plant_code=a.plant,
        customer_code=a.customer,
        vehicle_code=a.vehicle,
        supplier_code=a.supplier,
        note=a.note or "",
    ), 0


def _trolley_overdue(db: Database, a: Args) -> Result:
    return c.negative(trolley_reports.overdue(db, a.as_of, a.days))


def _maintenance_advance(db: Database, a: Args) -> Result:
    return trolley_maintenance.advance_maintenance(
        db,
        c.actor_from(a),
        a.code,
        a.action,
        a.on,
        cost_cents=parse_cents(a.cost, "cost") if a.cost is not None else None,
        condition_after=a.condition_after,
    ), 0


def register_trolleys(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "trolley-add": (
                "add a trolley, cage or roll container",
                _trolley_add,
                (
                    req("--code"),
                    req("--kind"),
                    req("--home-plant"),
                    req("--name"),
                    int_arg("--capacity-pieces"),
                    int_arg("--capacity-grams"),
                    req("--purchase-cost"),
                    req("--acquired-on"),
                    int_arg("--useful-life-months"),
                    int_arg("--service-interval-days"),
                ),
            ),
            "trolley-list": (
                "list the trolley fleet",
                lambda db, a: (
                    trolleys.list_trolleys(db, a.status, a.kind, a.customer, a.limit),
                    0,
                ),
                ("--status", "--kind", "--customer", LIMIT),
            ),
            "trolley-show": (
                "show one trolley",
                lambda db, a: (trolleys.get_trolley(db, a.code), 0),
                ("code",),
            ),
            "trolley-move": (
                "move a trolley to a plant/customer/vehicle/supplier",
                _trolley_move,
                (
                    "code",
                    req("--to-kind"),
                    req("--at"),
                    int_arg("--load-pieces"),
                    int_arg("--load-grams"),
                    "--plant",
                    "--customer",
                    "--vehicle",
                    "--supplier",
                    "--note",
                ),
            ),
            "trolley-history": (
                "movement history for one trolley",
                lambda db, a: (trolleys.list_movements(db, a.code, a.limit), 0),
                ("code", LIMIT),
            ),
            "trolley-advance": (
                "declare lost, recover, write off or retire a trolley",
                lambda db, a: (
                    trolley_maintenance.advance_trolley(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.action,
                        a.at,
                        reason=a.reason or "",
                        plant_code=a.plant,
                        condition=a.condition,
                    ),
                    0,
                ),
                ("code", "action", req("--at"), "--reason", "--plant", "--condition"),
            ),
            "maintenance-schedule": (
                "schedule trolley service, repair or inspection",
                lambda db, a: (
                    trolley_maintenance.schedule_maintenance(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.trolley,
                        a.kind,
                        a.scheduled_on,
                        a.notes or "",
                    ),
                    0,
                ),
                (
                    req("--code"),
                    req("--trolley"),
                    req("--kind"),
                    req("--scheduled-on"),
                    "--notes",
                ),
            ),
            "maintenance-list": (
                "list trolley maintenance jobs",
                lambda db, a: (
                    trolley_maintenance.list_maintenance(db, a.trolley, a.status, a.limit),
                    0,
                ),
                ("--trolley", "--status", LIMIT),
            ),
            "maintenance-advance": (
                "start, complete or cancel a maintenance job",
                _maintenance_advance,
                ("code", "action", req("--on"), "--cost", "--condition-after"),
            ),
            "trolley-census": (
                "fleet census, book value and maintenance due",
                lambda db, a: (trolley_reports.census(db, a.as_of), 0),
                (req("--as-of"),),
            ),
            "trolley-overdue": (
                "trolleys out too long or lost (exit 1 when any)",
                _trolley_overdue,
                (req("--as-of"), int_arg("--days")),
            ),
        },
    )
