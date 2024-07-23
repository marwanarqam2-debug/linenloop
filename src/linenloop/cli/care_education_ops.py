"""Care & education ops leaves: calendar, plans, lockers, lost, billing.

Exit 1 is the negative answer: a par report with shortages, a
billing split that does not reconcile (it always should; the exit
code is the alarm), lost property listed past retention. Dates are
explicit wherever a figure depends on them. Leaves are table-driven
through ``cli/common.call_handler``; the par report, the branching
lost list and the billing-split alarm stay hand-written.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    careedu_billing,
    careedu_calendar,
    careedu_credits,
    careedu_lockers,
    careedu_lost,
    careedu_subscriptions,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG
STATUS = "--status"
call = c.call_handler

_term_add = call(
    careedu_calendar.add_term,
    "code",
    "institution",
    "kind",
    "name",
    "starts_on",
    "ends_on",
    "demand_bps",
    "par_bps",
    actor=True,
)
_term_list = call(careedu_calendar.list_terms, "institution", "limit")
_par_set = call(
    careedu_calendar.set_par_level, "institution", "item", "base_par", "min_par", actor=True
)
_demand_profile_add = call(
    careedu_calendar.add_demand_profile,
    "code",
    "institution",
    "kind",
    "pieces_per_person_week",
    "sports_kits_per_week",
    actor=True,
)
_demand_forecast = call(careedu_calendar.demand_forecast, "institution", "profile", "on", "days")
_plan_add = call(
    careedu_subscriptions.add_plan,
    "code",
    "institution",
    "name",
    "price",
    "credits",
    "period_days",
    "rollover_cap",
    "overage",
    actor=True,
    money=(("price", "plan price"), ("overage", "overage price")),
)
_plan_list = call(careedu_subscriptions.list_plans, "institution", "limit")
_subscription_add = call(
    careedu_subscriptions.add_subscription,
    "code",
    "person",
    "plan",
    "starts_on",
    "ends_on",
    actor=True,
)
_subscription_show = call(careedu_subscriptions.get_subscription, "code")
_credit_grant = call(
    careedu_credits.grant_credits, "code", "credits", "on", "reference", actor=True
)
_credit_use = call(careedu_credits.use_credits, "code", "credits", "on", "reference", actor=True)
_credit_balance = call(careedu_credits.credit_balance, "code")
_locker_add = call(careedu_lockers.add_locker, "code", "institution", "location", actor=True)
_locker_list = call(careedu_lockers.list_lockers, "institution", "status", "limit")
_drop_add = call(
    careedu_lockers.add_drop,
    "code",
    "person",
    "locker",
    "subscription",
    "credits",
    "pickup_code",
    "on",
    actor=True,
)
_drop_status = call(careedu_lockers.set_drop_status, "code", "status", "on", actor=True)
_drop_pickup = call(careedu_lockers.pickup_drop, "code", "pickup_code", "on", actor=True)
_drop_list = call(careedu_lockers.list_drops, "person", "status", "limit")
_lost_add = call(
    careedu_lost.add_lost_property,
    "code",
    "institution",
    "person",
    "category",
    "description",
    "found_on",
    actor=True,
)
_lost_claim = call(careedu_lost.claim_lost_property, "code", "collector", "on", actor=True)
_lost_dispose = call(
    careedu_lost.dispose_lost_property, "code", "method", "witness", "on", actor=True
)
_charge_add = call(
    careedu_billing.add_charge,
    "code",
    "person",
    "kind",
    "amount",
    "period_start",
    "period_end",
    "reference",
    actor=True,
    money=(("amount", "charge amount"),),
)
_charge_settle = call(careedu_billing.set_charge_status, "code", "status", "on", actor=True)


def _par_report(db: Database, a: Args) -> Result:
    result = careedu_calendar.par_report(
        db, a.institution, a.on, c.parse_quantities(a.on_hand, "on-hand")
    )
    return result, 1 if result["shortage_items"] else 0


def _lost_list(db: Database, a: Args) -> Result:
    if a.retention_due_as_of:
        rows = careedu_lost.retention_due(db, a.retention_due_as_of, a.limit)
        return rows, 1 if rows else 0
    return careedu_lost.list_lost_property(db, a.institution, a.status, a.limit), 0


def _billing_split(db: Database, a: Args) -> Result:
    result = careedu_billing.billing_split_report(db, a.institution, a.period_start, a.period_end)
    return result, 0 if result["reconciled"] else 1


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "term-add": (
                "add a term, holiday, exam or sports-season period",
                _term_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--kind"),
                    req("--name"),
                    req("--starts-on"),
                    req("--ends-on"),
                    int_arg("--demand-bps"),
                    int_arg("--par-bps"),
                ),
            ),
            "term-list": (
                "list calendar periods",
                _term_list,
                (req("--institution"), LIMIT),
            ),
            "par-set": (
                "state base and minimum par for one item",
                _par_set,
                (
                    req("--institution"),
                    req("--item"),
                    int_arg("--base-par"),
                    int_arg("--min-par"),
                ),
            ),
            "par-report": (
                "effective par against on-hand counts; exit 1 on shortage",
                _par_report,
                (req("--institution"), req("--on"), req("--on-hand")),
            ),
            "demand-profile-add": (
                "state weekly pieces per person and sports kits",
                _demand_profile_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--kind"),
                    int_arg("--pieces-per-person-week"),
                    int_arg("--sports-kits-per-week"),
                ),
            ),
            "demand-forecast": (
                "expected pieces over a stated horizon",
                _demand_forecast,
                (
                    req("--institution"),
                    req("--profile"),
                    req("--on"),
                    int_arg("--days"),
                ),
            ),
            "plan-add": (
                "add a student subscription plan",
                _plan_add,
                (
                    req("--code"),
                    req("--institution"),
                    req("--name"),
                    req("--price"),
                    int_arg("--credits"),
                    int_arg("--period-days"),
                    int_arg("--rollover-cap"),
                    req("--overage"),
                ),
            ),
            "plan-list": (
                "list subscription plans",
                _plan_list,
                ("--institution", LIMIT),
            ),
            "subscription-add": (
                "subscribe a student to a plan",
                _subscription_add,
                (
                    req("--code"),
                    req("--person"),
                    req("--plan"),
                    req("--starts-on"),
                    req("--ends-on"),
                ),
            ),
            "subscription-show": (
                "show a subscription with its credit balance",
                _subscription_show,
                ("code",),
            ),
            "subscription-status": (
                "pause, reactivate, cancel or expire a subscription",
                c.arg_status_handler(careedu_subscriptions.set_subscription_status),
                ("code", req("--status")),
            ),
            "credit-grant": (
                "grant a period's credits, expiring above the rollover cap",
                _credit_grant,
                ("code", int_arg("--credits"), req("--on"), dft("--reference", "")),
            ),
            "credit-use": (
                "spend credits; insufficient balance refuses",
                _credit_use,
                ("code", int_arg("--credits"), req("--on"), dft("--reference", "")),
            ),
            "credit-balance": (
                "credit balance and unused-credit liability",
                _credit_balance,
                ("code",),
            ),
            "locker-add": (
                "add a student drop-off locker",
                _locker_add,
                (req("--code"), req("--institution"), req("--location")),
            ),
            "locker-list": (
                "list lockers",
                _locker_list,
                ("--institution", STATUS, LIMIT),
            ),
            "drop-add": (
                "leave a bag in a locker, spending stated credits",
                _drop_add,
                (
                    req("--code"),
                    req("--person"),
                    req("--locker"),
                    dft("--subscription", ""),
                    int_arg("--credits"),
                    req("--pickup-code"),
                    req("--on"),
                ),
            ),
            "drop-status": (
                "advance a drop (pickup goes through drop-pickup)",
                _drop_status,
                ("code", req("--status"), req("--on")),
            ),
            "drop-pickup": (
                "collect a ready drop by its pickup code",
                _drop_pickup,
                ("code", req("--pickup-code"), req("--on")),
            ),
            "drop-list": (
                "list locker drops",
                _drop_list,
                ("--person", STATUS, LIMIT),
            ),
            "lost-add": (
                "log found property under the retention period",
                _lost_add,
                (
                    req("--code"),
                    req("--institution"),
                    dft("--person", ""),
                    req("--category"),
                    req("--description"),
                    req("--found-on"),
                ),
            ),
            "lost-claim": (
                "release held property to an authorised collector",
                _lost_claim,
                ("code", req("--collector"), req("--on")),
            ),
            "lost-dispose": (
                "dispose or donate after retention, witnessed",
                _lost_dispose,
                ("code", req("--method"), dft("--witness", ""), req("--on")),
            ),
            "lost-list": (
                "list lost property; --retention-due-as-of exits 1 when due",
                _lost_list,
                (
                    "--institution",
                    STATUS,
                    "--retention-due-as-of",
                    LIMIT,
                ),
            ),
            "charge-add": (
                "charge one person, split by their billing mode",
                _charge_add,
                (
                    req("--code"),
                    req("--person"),
                    req("--kind"),
                    req("--amount"),
                    req("--period-start"),
                    req("--period-end"),
                    dft("--reference", ""),
                ),
            ),
            "charge-settle": (
                "settle or waive a charge",
                _charge_settle,
                ("code", req("--status"), req("--on")),
            ),
            "billing-split": (
                "per-person and institution totals for a period",
                _billing_split,
                (req("--institution"), req("--period-start"), req("--period-end")),
            ),
        },
    )
