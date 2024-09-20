"""Workwear leaves: personalisation specs and orders.

Money arguments are decimal strings parsed exactly to integer
cents; fractional cents are refused by the money parser, as
everywhere else in the CLI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import personalisation_orders, personalisation_specs
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
LIMIT = c.LIMIT_ARG
OPT_INT = {"type": int}


_spec_add = c.call_handler(
    personalisation_specs.add_spec,
    "code",
    "customer",
    "name",
    "method",
    "placement",
    "width_mm",
    "height_mm",
    "colours",
    "max_chars",
    "setup",
    "unit",
    actor=True,
    money=(("setup", "setup price"), ("unit", "unit price")),
)


def _order_create(db: Database, a: Args) -> Result:
    return personalisation_orders.create_order(
        db,
        c.actor_from(a),
        a.code,
        a.spec,
        a.item,
        a.due_on,
        contract_code=a.contract,
        logo_ref=a.logo_ref or "",
    ), 0


def _order_line(db: Database, a: Args) -> Result:
    return personalisation_orders.add_order_line(
        db,
        c.actor_from(a),
        a.code,
        text_content=a.text or "",
        piece_tag=a.piece,
        wearer_code=a.wearer,
        quantity=a.quantity,
    ), 0


def _order_status(
    status: str, *, reason_arg: bool = False, completed_arg: bool = False
) -> c.Handler:
    def handle(db: Database, a: Args) -> Result:
        return personalisation_orders.set_order_status(
            db,
            c.actor_from(a),
            a.code,
            status,
            reason=a.reason if reason_arg else "",
            completed_on=a.completed_on if completed_arg else None,
        ), 0

    return handle


def register(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "spec-add": (
                "create a draft personalisation spec",
                _spec_add,
                c.spec(
                    "code! customer! name! method! placement! width-mm:int!",
                    "height-mm:int! colours! max-chars:int! setup! unit!",
                ),
            ),
            "spec-list": (
                "list personalisation specs",
                lambda db, a: (
                    personalisation_specs.list_specs(db, a.customer, a.status, a.limit),
                    0,
                ),
                c.spec("customer status @limit"),
            ),
            "spec-approve": (
                "approve a draft spec (second person)",
                c.status_handler(personalisation_specs.set_spec_status, "active"),
                c.spec("=code"),
            ),
            "order-create": (
                "open a personalisation order against an active spec",
                _order_create,
                c.spec("code! spec! item! due-on! contract logo-ref"),
            ),
            "order-line": (
                "add a garment line to a draft order",
                _order_line,
                c.spec("=code text piece wearer quantity:int=1"),
            ),
            "order-submit": (
                "submit an order for approval, freezing its total",
                _order_status("pending_approval"),
                c.spec("=code"),
            ),
            "order-approve": (
                "approve a submitted order (second person)",
                _order_status("approved"),
                c.spec("=code"),
            ),
            "order-reject": (
                "reject a submitted order with a reason",
                _order_status("rejected", reason_arg=True),
                c.spec("=code reason!"),
            ),
            "order-produce": (
                "move an approved order into production",
                _order_status("in_production"),
                c.spec("=code"),
            ),
            "order-complete": (
                "complete an order in production",
                _order_status("completed", completed_arg=True),
                c.spec("=code completed-on!"),
            ),
            "order-cancel": (
                "cancel an order with a reason",
                _order_status("cancelled", reason_arg=True),
                c.spec("=code reason!"),
            ),
            "order-list": (
                "list personalisation orders",
                lambda db, a: (
                    personalisation_orders.list_orders(db, a.customer, a.status, a.limit),
                    0,
                ),
                c.spec("customer status @limit"),
            ),
            "order-show": (
                "show one personalisation order with its lines",
                lambda db, a: (personalisation_orders.get_order(db, a.code), 0),
                c.spec("=code"),
            ),
        },
    )
