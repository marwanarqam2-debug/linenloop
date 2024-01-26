"""Banqueting leaves for the hospitality group.

Exit-1 negative: outstanding event pieces. Money arguments are
decimal strings parsed exactly to cents at this boundary.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import event_billing, event_lifecycle, event_orders, event_schedule, event_settlement
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


def _event_create(db: Database, a: Args) -> Result:
    return event_orders.create_event(
        db,
        c.actor_from(a),
        a.code,
        a.customer,
        a.site,
        a.plant,
        a.name,
        a.kind,
        a.venue,
        a.starts_at,
        a.ends_at,
        a.setup_at,
        a.teardown_at,
        a.guests,
        package_code=a.package,
        contract_code=a.contract,
        setup_fee_cents=parse_cents(a.setup_fee, "setup fee"),
        teardown_fee_cents=parse_cents(a.teardown_fee, "teardown fee"),
        damage_fee_cents=parse_cents(a.damage_fee, "damage fee per piece"),
        base_price_cents=parse_cents(a.base_price, "base price per guest"),
    ), 0


def _outstanding(db: Database, a: Args) -> Result:
    rows = event_settlement.outstanding_returns(db, a.as_of)
    return rows, 1 if rows else 0


def register_into(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "event-create": (
                "create a draft banqueting event order",
                _event_create,
                (
                    "code",
                    req("--customer"),
                    req("--site"),
                    req("--plant"),
                    req("--name"),
                    req("--kind"),
                    req("--venue"),
                    req("--starts-at"),
                    req("--ends-at"),
                    req("--setup-at"),
                    req("--teardown-at"),
                    int_arg("--guests"),
                    "--package",
                    "--contract",
                    dft("--setup-fee", "0.00"),
                    dft("--teardown-fee", "0.00"),
                    dft("--damage-fee", "0.00"),
                    dft("--base-price", "0.00"),
                ),
            ),
            "event-line": (
                "set a manual linen line on a draft event",
                lambda db, a: (
                    event_orders.set_event_line(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.item,
                        a.quantity,
                        parse_cents(a.unit_price, "unit price"),
                    ),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity"), req("--unit-price")),
            ),
            "event-list": (
                "list event orders",
                lambda db, a: (
                    event_orders.list_events(
                        db, a.customer, a.site, a.status, a.event_date, a.limit
                    ),
                    0,
                ),
                ("--customer", "--site", "--status", "--event-date", LIMIT),
            ),
            "event-show": (
                "show an event with lines and estimate",
                lambda db, a: (event_orders.get_event(db, a.code), 0),
                ("code",),
            ),
            "event-confirm": (
                "confirm an event and create its tasks",
                lambda db, a: (
                    event_lifecycle.confirm_event(db, c.actor_from(a), a.code, a.crew_size),
                    0,
                ),
                ("code", int_arg("--crew-size", 2)),
            ),
            "event-cancel": (
                "cancel a draft/confirmed event, pricing the fee",
                lambda db, a: (
                    event_lifecycle.cancel_event(db, c.actor_from(a), a.code, a.on, a.reason),
                    0,
                ),
                ("code", req("--on"), req("--reason")),
            ),
            "event-advance": (
                "advance setup/in-service/teardown/completed",
                lambda db, a: (
                    event_settlement.advance_event(
                        db,
                        c.actor_from(a),
                        a.code,
                        a.to,
                        declare_unreturned_lost=a.declare_unreturned_lost,
                    ),
                    0,
                ),
                ("code", req("--to"), c.flag("--declare-unreturned-lost")),
            ),
            "event-tasks": (
                "list event setup/teardown tasks",
                lambda db, a: (
                    event_schedule.list_tasks(db, a.event, a.status, a.on_date, a.limit),
                    0,
                ),
                ("--event", "--status", "--on-date", LIMIT),
            ),
            "task-done": (
                "complete an event task",
                lambda db, a: (
                    event_schedule.complete_task(db, c.actor_from(a), a.code, a.completed_at),
                    0,
                ),
                ("code", "--completed-at"),
            ),
            "task-reschedule": (
                "reschedule a pending event task",
                lambda db, a: (
                    event_schedule.reschedule_task(
                        db, c.actor_from(a), a.code, a.scheduled_at, a.reason
                    ),
                    0,
                ),
                ("code", req("--scheduled-at"), req("--reason")),
            ),
            "event-deliver": (
                "record linen delivered to an event",
                lambda db, a: (
                    event_settlement.record_delivery(
                        db, c.actor_from(a), a.code, a.item, a.quantity
                    ),
                    0,
                ),
                ("code", req("--item"), int_arg("--quantity")),
            ),
            "event-return": (
                "record returned/damaged/lost event linen",
                lambda db, a: (
                    event_settlement.record_return(
                        db, c.actor_from(a), a.code, a.item, a.returned, a.damaged, a.lost
                    ),
                    0,
                ),
                (
                    "code",
                    req("--item"),
                    int_arg("--returned"),
                    int_arg("--damaged"),
                    int_arg("--lost"),
                ),
            ),
            "event-outstanding": (
                "event pieces delivered but not settled",
                _outstanding,
                ("--as-of",),
            ),
            "event-bill": (
                "bill a completed event",
                lambda db, a: (
                    event_billing.bill_event(
                        db, c.actor_from(a), a.code, a.event, a.issued_on, a.due_days, a.tax_bps
                    ),
                    0,
                ),
                (
                    "code",
                    req("--event"),
                    req("--issued-on"),
                    int_arg("--due-days"),
                    int_arg("--tax-bps"),
                ),
            ),
            "bill-show": (
                "show an event bill with its lines",
                lambda db, a: (event_billing.get_bill(db, a.code), 0),
                ("code",),
            ),
            "bill-pay": (
                "pay an event bill exactly",
                lambda db, a: (
                    event_billing.pay_bill(
                        db,
                        c.actor_from(a),
                        a.code,
                        parse_cents(a.amount, "payment amount"),
                        a.paid_on,
                        a.method,
                    ),
                    0,
                ),
                ("code", req("--amount"), req("--paid-on"), req("--method")),
            ),
            "bill-void": (
                "void an issued event bill (second person)",
                lambda db, a: (event_billing.void_bill(db, c.actor_from(a), a.code, a.reason), 0),
                ("code", req("--reason")),
            ),
        },
    )
