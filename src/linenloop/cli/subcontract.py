"""Subcontractor carrier command group: rates, assignments, settlement.

Exit 1 follows the house negative-answer convention: unpaid
settlement balances.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import carrier_assignments, carriers
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


def _carrier_add(db: Database, a: Args) -> Result:
    return (
        carriers.add_carrier(
            db, c.actor_from(a), a.code, a.name, a.email, a.phone, a.payment_terms_days
        ),
        0,
    )


def _carrier_list(db: Database, a: Args) -> Result:
    return carriers.list_carriers(db, a.status, a.limit), 0


def _carrier_rate(db: Database, a: Args) -> Result:
    return (
        carriers.add_rate(
            db,
            c.actor_from(a),
            a.carrier,
            a.scope_kind,
            a.scope,
            a.kind,
            a.rate_cents,
            a.effective_from,
            a.effective_to,
        ),
        0,
    )


def _carrier_rates(db: Database, a: Args) -> Result:
    return carriers.list_rates(db, a.carrier), 0


def _carrier_quote(db: Database, a: Args) -> Result:
    return carriers.quote(db, a.carrier, a.scope_kind, a.scope, a.kind, a.quantity, a.on), 0


def _carrier_assign(db: Database, a: Args) -> Result:
    return (
        carrier_assignments.assign_carrier(
            db,
            c.actor_from(a),
            a.code,
            a.carrier,
            a.assigned_on,
            a.quoted_cents,
            a.route,
            a.delivery,
        ),
        0,
    )


def _carrier_assignments(db: Database, a: Args) -> Result:
    return carrier_assignments.list_assignments(db, a.carrier, a.status, a.limit), 0


def _carrier_complete(db: Database, a: Args) -> Result:
    return (
        carrier_assignments.complete_assignment(
            db, c.actor_from(a), a.code, a.actual_cents, a.completed_on
        ),
        0,
    )


def _carrier_invoice(db: Database, a: Args) -> Result:
    return carrier_assignments.invoice_assignment(db, c.actor_from(a), a.code, a.reference), 0


def _carrier_pay(db: Database, a: Args) -> Result:
    return carrier_assignments.pay_assignment(db, c.actor_from(a), a.code, a.paid_on), 0


def _carrier_settlement(db: Database, a: Args) -> Result:
    result = carrier_assignments.settlement_report(db, a.period_start, a.period_end, a.carrier)
    return result, 1 if result["unpaid_cents"] else 0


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
