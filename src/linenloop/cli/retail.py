"""Retail command group: stores, machines, tills, plans, members.

The consumer face of the laundry -- laundrette point of sale,
wash-and-fold subscriptions and loyalty. Money enters as decimal
strings and is parsed to exact cents by the shared
``call_handler``. Exit 1 is the negative answer: a till carrying
variance, a machine board with problems, a statement that does
not reconcile. Order, refund and overview leaves live in
:mod:`linenloop.cli.retail_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    retail_loyalty,
    retail_members,
    retail_plans,
    retail_pos,
    retail_stores,
    retail_subscriptions,
    retail_tills,
)
from linenloop.cli import common as c
from linenloop.cli import retail_ops
from linenloop.cli.common import call_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

st, pos = retail_stores, retail_pos
pl, mb = retail_plans, retail_members
sub, loy = retail_subscriptions, retail_loyalty


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "retail",
        "retail and consumer: laundrette POS, subscriptions, loyalty, orders, refunds",
    )
    c.register_table(
        group,
        {
            "store-add": (
                "register a laundrette store with its consumer tax rate",
                call_handler(st.add_store, "code", "name", "tax_bps", "address", actor=True),
                c.spec("code! name! tax-bps:int=0 address:default="),
            ),
            "store-list": (
                "laundrette stores",
                call_handler(st.list_stores, "status", "limit"),
                c.spec("status @limit"),
            ),
            "store-status": (
                "suspend, reactivate or close a store",
                call_handler(st.set_store_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "machine-add": (
                "register a coin-op machine (price in whole coins)",
                call_handler(
                    st.add_machine,
                    "code",
                    "store",
                    "kind",
                    "capacity_grams",
                    "cycle_price",
                    "cycle_minutes",
                    "coin_value",
                    actor=True,
                    money=(
                        ("cycle_price", "cycle price"),
                        ("coin_value", "coin value"),
                    ),
                ),
                c.spec(
                    "code! store! kind! capacity-grams:int! cycle-price!",
                    "cycle-minutes:int! coin-value:default=0.25",
                ),
            ),
            "machine-list": (
                "coin-op machines, optionally by store or status",
                call_handler(st.list_machines, "store", "status", "limit"),
                c.spec("store status @limit"),
            ),
            "machine-status": (
                "take a machine out of service, return or retire it",
                call_handler(st.set_machine_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "till-open": (
                "open a store till session with a counted float",
                call_handler(
                    retail_tills.open_till,
                    "code",
                    "store",
                    "opened_on",
                    "float",
                    actor=True,
                    money=(("float", "opening float"),),
                ),
                c.spec("code! store! opened-on! float!"),
            ),
            "till-movement": (
                "payout, safe drop or float move on an open till",
                call_handler(
                    retail_tills.till_movement,
                    "code",
                    "kind",
                    "amount",
                    "on",
                    "reference",
                    "reason",
                    actor=True,
                    money=(("amount", "amount"),),
                ),
                c.spec("=code kind! amount! on! reference! reason:default="),
            ),
            "till-close": (
                "count the drawer and close (variance needs a reason)",
                call_handler(
                    retail_tills.close_till,
                    "code",
                    "counted",
                    "closed_on",
                    "variance_reason",
                    actor=True,
                    money=(("counted", "counted cash"),),
                ),
                c.spec("=code counted! closed-on! variance-reason:default="),
            ),
            "till-show": (
                "expected cash by source (exit 1 on variance)",
                call_handler(retail_tills.till_statement, "code", negative_key="has_variance"),
                c.spec("=code"),
            ),
            "cycle-sale": (
                "sell coin-op cycles through the open till",
                call_handler(
                    pos.record_cycle_sale,
                    "machine",
                    "till",
                    "cycles",
                    "tender",
                    "on",
                    "member",
                    "reference",
                    actor=True,
                ),
                c.spec(
                    "machine! till! cycles:int! tender! on!",
                    "member:default= reference:default=",
                ),
            ),
            "machine-board": (
                "one store-day of machines (exit 1 on problems)",
                call_handler(pos.machine_board, "store", "on", negative_key="has_problems"),
                c.spec("store! on!"),
            ),
            "plan-add": (
                "define a wash-and-fold plan (credits, rollover cap, value)",
                call_handler(
                    pl.add_plan,
                    "code",
                    "name",
                    "price",
                    "period_days",
                    "credits",
                    "credit_value",
                    "rollover_cap",
                    actor=True,
                    money=(
                        ("price", "price"),
                        ("credit_value", "credit value"),
                    ),
                ),
                c.spec(
                    "code! name! price! period-days:int! credits:int!",
                    "credit-value! rollover-cap:int=0",
                ),
            ),
            "plan-list": (
                "wash-and-fold plans",
                call_handler(pl.list_plans, "status", "limit"),
                c.spec("status @limit"),
            ),
            "plan-retire": (
                "retire a plan to new subscriptions",
                call_handler(pl.retire_plan, "code", actor=True),
                c.spec("=code"),
            ),
            "member-add": (
                "register a consumer member",
                call_handler(mb.add_member, "code", "name", "email", "phone", actor=True),
                c.spec("code! name! email:default= phone:default="),
            ),
            "member-show": (
                "one member with tier and points",
                call_handler(mb.get_member, "code"),
                c.spec("=code"),
            ),
            "member-status": (
                "suspend, reactivate or close a member",
                call_handler(mb.set_member_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "subscription-add": (
                "subscribe a member and grant the first period's credits",
                call_handler(
                    sub.add_subscription,
                    "code",
                    "member",
                    "plan",
                    "store",
                    "started_on",
                    actor=True,
                ),
                c.spec("code! member! plan! store! started-on!"),
            ),
            "subscription-renew": (
                "renew: roll over to the cap, expire excess, grant anew",
                call_handler(sub.renew_subscription, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "subscription-status": (
                "pause, resume or cancel a subscription",
                call_handler(
                    sub.set_subscription_status,
                    "code",
                    "status",
                    "on",
                    "reason",
                    actor=True,
                ),
                c.spec("=code status! on! reason:default="),
            ),
            "credit-statement": (
                "credit ledger and balance (exit 1 if unreconciled)",
                call_handler(sub.credit_statement, "code", negative_unless_key="reconciled"),
                c.spec("=code"),
            ),
            "credit-adjust": (
                "goodwill or correction credits, signed, with a reason",
                call_handler(
                    sub.adjust_credits,
                    "code",
                    "credits",
                    "on",
                    "reference",
                    "reason",
                    actor=True,
                ),
                c.spec("=code credits:int! on! reference! reason!"),
            ),
            "loyalty-statement": (
                "points ledger, tier and balance (exit 1 if unreconciled)",
                call_handler(loy.loyalty_statement, "code", negative_unless_key="reconciled"),
                c.spec("=code"),
            ),
            "loyalty-adjust": (
                "goodwill or correction points, signed, with a reason",
                call_handler(
                    loy.adjust_points,
                    "code",
                    "points",
                    "on",
                    "reference",
                    "reason",
                    actor=True,
                ),
                c.spec("=code points:int! on! reference! reason!"),
            ),
            "loyalty-expire": (
                "expire points after stated earn inactivity",
                call_handler(loy.expire_points, "code", "as_of", "inactive_days", actor=True),
                c.spec("=code as-of! inactive-days:int=365"),
            ),
        },
    )
    retail_ops.register_ops(group)
