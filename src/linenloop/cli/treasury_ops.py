"""Treasury ops leaves: settlements, dunning, promises, revenue.

Registered into the ``treasury`` group by :mod:`linenloop.cli.treasury`.
Exit 1 is the negative answer throughout: partial imports, open
exceptions, broken promises, unreconciled deferred revenue.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    dunning_policies,
    dunning_runs,
    finance2_reports,
    gateways,
    promises,
    revenue,
    revenue_recognition,
    settlement_match,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.money import parse_cents

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
BASE = dft("--base", ".")


_gateway_add = c.call_handler(
    gateways.add_gateway,
    "code",
    "name",
    "fee_bps",
    "fee_tolerance",
    actor=True,
    money=(("fee_tolerance", "fee tolerance"),),
)


def _settlement_import(db: Database, a: Args) -> Result:
    result = gateways.import_settlement_file(
        db, c.actor_from(a), a.code, a.gateway, a.path, a.format, a.base
    )
    return result, 1 if result["status"] == "partial" else 0


_settlement_show = c.call_handler(
    gateways.get_settlement_batch, "code", negative_key="open_exceptions"
)


_settlement_match = c.call_handler(
    settlement_match.match_settlement_batch, "code", actor=True, negative_key="open_exceptions"
)


def _settlement_exceptions(db: Database, a: Args) -> Result:
    rows = settlement_match.list_exceptions(db, a.code, a.status, a.limit)
    return rows, 1 if rows and (a.status or "open") == "open" else 0


_settlement_resolve = c.call_handler(
    settlement_match.resolve_exception, "id", "outcome", "resolution", actor=True
)


_settlement_manual = c.call_handler(
    settlement_match.manual_match, "code", "settlement_ref", "payment", "reason", actor=True
)


_settlement_summary = c.call_handler(
    finance2_reports.settlement_summary,
    "period_start",
    "period_end",
    negative_key="open_exceptions",
)


def _policy_add(db: Database, a: Args) -> Result:
    return dunning_policies.create_policy(
        db, c.actor_from(a), a.code, a.name, dunning_policies.parse_steps(a.steps)
    ), 0


_policy_list = c.call_handler(dunning_policies.list_policies, "status", "limit")


_dunning_run = c.call_handler(
    dunning_runs.run_policy, "code", "policy", "as_of", actor=True, negative_key="created"
)


_dunning_items = c.call_handler(dunning_runs.list_items, "run", "invoice", "status", "limit")


_dunning_item_status = c.call_handler(
    dunning_runs.set_item_status, "id", "status", "on", actor=True
)


def _promise_add(db: Database, a: Args) -> Result:
    return promises.record_promise(
        db,
        c.actor_from(a),
        a.code,
        a.invoice,
        parse_cents(a.amount, "promised amount"),
        a.promised_on,
        a.grace_days,
        a.channel,
        a.contact or "",
        a.override_reason or "",
    ), 0


_promise_list = c.call_handler(promises.list_promises, "status", "invoice", "limit")


_promise_evaluate = c.call_handler(
    promises.evaluate_promises, "as_of", actor=True, negative_key="broken"
)


_promise_cancel = c.call_handler(promises.cancel_promise, "code", "reason", actor=True)


_revenue_add = c.call_handler(
    revenue.create_schedule,
    "code",
    "description",
    "total",
    "starts_on",
    "ends_on",
    "method",
    "customer",
    "invoice",
    actor=True,
    money=(("total", "schedule total"),),
)


_revenue_show = c.call_handler(revenue.get_schedule, "code")


_revenue_recognize = c.call_handler(revenue_recognition.recognize_due, "code", "as_of", actor=True)


_revenue_reverse = c.call_handler(revenue_recognition.reverse_entry, "code", "reason", actor=True)


_revenue_deferred = c.call_handler(
    revenue_recognition.deferred_report, "as_of", negative_key="unreconciled"
)


_revenue_waterfall = c.call_handler(
    finance2_reports.revenue_waterfall, "as_of", "months", negative_key="overdue_pending_cents"
)


_dunning_preview = c.call_handler(
    dunning_runs.preview_policy, "policy", "as_of", negative_key="would_create"
)


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "gateway-add": (
                "register a payment gateway with its contracted fee",
                _gateway_add,
                (
                    req("--code"),
                    req("--name"),
                    int_arg("--fee-bps"),
                    req("--fee-tolerance"),
                ),
            ),
            "settlement-import": (
                "import a gateway settlement file (exit 1 when partial)",
                _settlement_import,
                (req("--code"), req("--gateway"), "path", dft("--format", "csv"), BASE),
            ),
            "settlement-show": (
                "one settlement batch (exit 1 with open exceptions)",
                _settlement_show,
                ("code",),
            ),
            "settlement-match": (
                "match a batch to customer payments exactly",
                _settlement_match,
                ("code",),
            ),
            "settlement-exceptions": (
                "settlement exceptions for a batch (exit 1 when open ones listed)",
                _settlement_exceptions,
                ("code", dft("--status", "open"), LIMIT),
            ),
            "settlement-resolve": (
                "resolve or waive one settlement exception",
                _settlement_resolve,
                (int_arg("--id"), req("--outcome"), req("--resolution")),
            ),
            "settlement-manual-match": (
                "match one line to a named payment, exactness still checked",
                _settlement_manual,
                ("code", req("--settlement-ref"), req("--payment"), req("--reason")),
            ),
            "settlement-summary": (
                "settled money by gateway over a period",
                _settlement_summary,
                c.PERIOD_ARGS,
            ),
            "dunning-policy-add": (
                "create an escalation policy (steps DAYS:ACTION:WAIT[:FEE])",
                _policy_add,
                (req("--code"), req("--name"), req("--steps")),
            ),
            "dunning-policy-list": (
                "dunning policies with steps",
                _policy_list,
                ("--status", LIMIT),
            ),
            "dunning-preview": (
                "what a dunning run would do, without writing",
                _dunning_preview,
                (req("--policy"), req("--as-of")),
            ),
            "dunning-run": (
                "apply a policy to overdue invoices (exit 1 when items created)",
                _dunning_run,
                (req("--code"), req("--policy"), req("--as-of")),
            ),
            "dunning-items": (
                "dunning run items",
                _dunning_items,
                ("--run", "--invoice", "--status", LIMIT),
            ),
            "dunning-item-status": (
                "mark a dunning item sent, acknowledged or cancelled",
                _dunning_item_status,
                (int_arg("--id"), req("--status"), req("--on")),
            ),
            "promise-add": (
                "record a promise to pay against an invoice",
                _promise_add,
                (
                    req("--code"),
                    req("--invoice"),
                    req("--amount"),
                    req("--promised-on"),
                    int_arg("--grace-days"),
                    req("--channel"),
                    "--contact",
                    "--override-reason",
                ),
            ),
            "promise-list": (
                "promises to pay",
                _promise_list,
                ("--status", "--invoice", LIMIT),
            ),
            "promise-evaluate": (
                "settle active promises as kept or broken (exit 1 when broken)",
                _promise_evaluate,
                (req("--as-of"),),
            ),
            "promise-cancel": (
                "cancel an active promise",
                _promise_cancel,
                ("code", req("--reason")),
            ),
            "revenue-schedule-add": (
                "create a deferred-revenue schedule with monthly lines",
                _revenue_add,
                (
                    req("--code"),
                    req("--description"),
                    req("--total"),
                    req("--starts-on"),
                    req("--ends-on"),
                    req("--method"),
                    "--customer",
                    "--invoice",
                ),
            ),
            "revenue-schedule-show": (
                "one schedule with lines and deferred balance",
                _revenue_show,
                ("code",),
            ),
            "revenue-recognize": (
                "recognise schedule lines whose period has ended",
                _revenue_recognize,
                ("code", req("--as-of")),
            ),
            "revenue-reverse": (
                "reverse the latest recognition entry of a schedule",
                _revenue_reverse,
                ("code", req("--reason")),
            ),
            "revenue-deferred": (
                "deferred revenue report (exit 1 when unreconciled)",
                _revenue_deferred,
                (req("--as-of"),),
            ),
            "revenue-waterfall": (
                "when pending deferred revenue lands, by month",
                _revenue_waterfall,
                (req("--as-of"), int_arg("--months")),
            ),
        },
    )
    c.code_leaf(group, "gateway-retire", "retire a payment gateway", gateways.retire_gateway)
    c.code_leaf(
        group,
        "dunning-policy-retire",
        "retire a dunning policy",
        dunning_policies.retire_policy,
    )
    c.code_leaf(
        group,
        "revenue-activate",
        "activate a revenue schedule",
        revenue.activate_schedule,
    )
    # Cancel needs a reason, so it is a table leaf rather than code_leaf.
    c.leaf(
        group,
        "revenue-cancel",
        "cancel a revenue schedule with nothing recognised",
        lambda db, a: (
            revenue.cancel_schedule(db, c.actor_from(a), a.code, a.reason),
            0,
        ),
        "code",
        req("--reason"),
    )
