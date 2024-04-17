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


def _gateway_add(db: Database, a: Args) -> Result:
    return gateways.add_gateway(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.fee_bps,
        parse_cents(a.fee_tolerance, "fee tolerance"),
    ), 0


def _settlement_import(db: Database, a: Args) -> Result:
    result = gateways.import_settlement_file(
        db, c.actor_from(a), a.code, a.gateway, a.path, a.format, a.base
    )
    return result, 1 if result["status"] == "partial" else 0


def _settlement_show(db: Database, a: Args) -> Result:
    result = gateways.get_settlement_batch(db, a.code)
    return result, 1 if result["open_exceptions"] else 0


def _settlement_match(db: Database, a: Args) -> Result:
    result = settlement_match.match_settlement_batch(db, c.actor_from(a), a.code)
    return result, 1 if result["open_exceptions"] else 0


def _settlement_exceptions(db: Database, a: Args) -> Result:
    rows = settlement_match.list_exceptions(db, a.code, a.status, a.limit)
    return rows, 1 if rows and (a.status or "open") == "open" else 0


def _settlement_resolve(db: Database, a: Args) -> Result:
    return settlement_match.resolve_exception(db, c.actor_from(a), a.id, a.outcome, a.resolution), 0


def _settlement_manual(db: Database, a: Args) -> Result:
    return settlement_match.manual_match(
        db, c.actor_from(a), a.code, a.settlement_ref, a.payment, a.reason
    ), 0


def _settlement_summary(db: Database, a: Args) -> Result:
    result = finance2_reports.settlement_summary(db, a.period_start, a.period_end)
    return result, 1 if result["open_exceptions"] else 0


def _policy_add(db: Database, a: Args) -> Result:
    return dunning_policies.create_policy(
        db, c.actor_from(a), a.code, a.name, dunning_policies.parse_steps(a.steps)
    ), 0


def _policy_list(db: Database, a: Args) -> Result:
    return dunning_policies.list_policies(db, a.status, a.limit), 0


def _dunning_run(db: Database, a: Args) -> Result:
    result = dunning_runs.run_policy(db, c.actor_from(a), a.code, a.policy, a.as_of)
    return result, 1 if result["created"] else 0


def _dunning_items(db: Database, a: Args) -> Result:
    return dunning_runs.list_items(db, a.run, a.invoice, a.status, a.limit), 0


def _dunning_item_status(db: Database, a: Args) -> Result:
    return dunning_runs.set_item_status(db, c.actor_from(a), a.id, a.status, a.on), 0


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


def _promise_list(db: Database, a: Args) -> Result:
    return promises.list_promises(db, a.status, a.invoice, a.limit), 0


def _promise_evaluate(db: Database, a: Args) -> Result:
    result = promises.evaluate_promises(db, c.actor_from(a), a.as_of)
    return result, 1 if result["broken"] else 0


def _promise_cancel(db: Database, a: Args) -> Result:
    return promises.cancel_promise(db, c.actor_from(a), a.code, a.reason), 0


def _revenue_add(db: Database, a: Args) -> Result:
    return revenue.create_schedule(
        db,
        c.actor_from(a),
        a.code,
        a.description,
        parse_cents(a.total, "schedule total"),
        a.starts_on,
        a.ends_on,
        a.method,
        a.customer,
        a.invoice,
    ), 0


def _revenue_show(db: Database, a: Args) -> Result:
    return revenue.get_schedule(db, a.code), 0


def _revenue_recognize(db: Database, a: Args) -> Result:
    return revenue_recognition.recognize_due(db, c.actor_from(a), a.code, a.as_of), 0


def _revenue_reverse(db: Database, a: Args) -> Result:
    return revenue_recognition.reverse_entry(db, c.actor_from(a), a.code, a.reason), 0


def _revenue_deferred(db: Database, a: Args) -> Result:
    result = revenue_recognition.deferred_report(db, a.as_of)
    return result, 1 if result["unreconciled"] else 0


def _revenue_waterfall(db: Database, a: Args) -> Result:
    result = finance2_reports.revenue_waterfall(db, a.as_of, a.months)
    return result, 1 if result["overdue_pending_cents"] else 0


def _dunning_preview(db: Database, a: Args) -> Result:
    result = dunning_runs.preview_policy(db, a.policy, a.as_of)
    return result, 1 if result["would_create"] else 0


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
