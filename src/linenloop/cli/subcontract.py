"""Subcontractor carrier command group: rates, assignments, settlement.

Exit 1 follows the house negative-answer convention: unpaid
settlement balances.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import carrier_assignments, carriers
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


_carrier_add = c.call_handler(
    carriers.add_carrier, "code", "name", "email", "phone", "payment_terms_days", actor=True
)


_carrier_list = c.call_handler(carriers.list_carriers, "status", "limit")


_carrier_rate = c.call_handler(
    carriers.add_rate,
    "carrier",
    "scope_kind",
    "scope",
    "kind",
    "rate_cents",
    "effective_from",
    "effective_to",
    actor=True,
)


_carrier_rates = c.call_handler(carriers.list_rates, "carrier")


_carrier_quote = c.call_handler(
    carriers.quote, "carrier", "scope_kind", "scope", "kind", "quantity", "on"
)


_carrier_assign = c.call_handler(
    carrier_assignments.assign_carrier,
    "code",
    "carrier",
    "assigned_on",
    "quoted_cents",
    "route",
    "delivery",
    actor=True,
)


_carrier_assignments = c.call_handler(
    carrier_assignments.list_assignments, "carrier", "status", "limit"
)


_carrier_complete = c.call_handler(
    carrier_assignments.complete_assignment, "code", "actual_cents", "completed_on", actor=True
)


_carrier_invoice = c.call_handler(
    carrier_assignments.invoice_assignment, "code", "reference", actor=True
)


_carrier_pay = c.call_handler(carrier_assignments.pay_assignment, "code", "paid_on", actor=True)


_carrier_settlement = c.call_handler(
    carrier_assignments.settlement_report,
    "period_start",
    "period_end",
    "carrier",
    negative_key="unpaid_cents",
)


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "carrier", "subcontractor carriers and settlement")
    scope_args = (req("--scope-kind"), req("--scope"), req("--kind"))
    c.register_table(
        g,
        {
            "add": (
                "add a carrier",
                _carrier_add,
                (
                    req("--code"),
                    req("--name"),
                    dft("--email", ""),
                    dft("--phone", ""),
                    int_arg("--payment-terms-days", 30),
                ),
            ),
            "rate": (
                "add an effective-dated rate",
                _carrier_rate,
                (
                    req("--carrier"),
                    *scope_args,
                    int_arg("--rate-cents"),
                    req("--effective-from"),
                    "--effective-to",
                ),
            ),
            "rates": ("list a carrier's rates", _carrier_rates, (req("--carrier"),)),
            "quote": (
                "quote work at the rate in force",
                _carrier_quote,
                (req("--carrier"), *scope_args, int_arg("--quantity"), req("--on")),
            ),
            "assign": (
                "assign work to a carrier",
                _carrier_assign,
                (
                    req("--code"),
                    req("--carrier"),
                    req("--assigned-on"),
                    int_arg("--quoted-cents"),
                    "--route",
                    "--delivery",
                ),
            ),
            "assignment": (
                "show one assignment",
                lambda db, a: (carrier_assignments.get_assignment(db, a.code), 0),
                ("code",),
            ),
            "assignments": (
                "list assignments",
                _carrier_assignments,
                ("--carrier", "--status", LIMIT),
            ),
            "complete": (
                "complete at actual amount",
                _carrier_complete,
                ("code", int_arg("--actual-cents"), "--completed-on"),
            ),
            "invoice": (
                "record a carrier invoice reference",
                _carrier_invoice,
                ("code", req("--reference")),
            ),
            "pay": ("mark an assignment paid", _carrier_pay, ("code", req("--paid-on"))),
            "cancel": (
                "cancel an open assignment",
                lambda db, a: (
                    carrier_assignments.cancel_assignment(db, c.actor_from(a), a.code),
                    0,
                ),
                ("code",),
            ),
            "settlement": (
                "settlement (exit 1 while unpaid)",
                _carrier_settlement,
                (*PERIOD, "--carrier"),
            ),
        },
    )
    c.list_leaf(g, "list carriers", _carrier_list, "--status")
    c.show_leaf(g, "carrier", carriers.get_carrier)
    c.register_status_verbs(
        g,
        "carrier",
        (("pause", "paused"), ("activate", "active"), ("retire", "retired")),
        carriers.set_carrier_status,
    )
