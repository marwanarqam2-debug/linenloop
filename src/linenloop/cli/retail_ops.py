"""Retail operations leaves: consumer orders, refunds, overview.

Shares the ``retail`` group registered in
:mod:`linenloop.cli.retail`. Exit 1 is the negative answer: a
period overview carrying till variance, open chargebacks or
overdue ready orders.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import retail_order_payments, retail_orders, retail_pos, retail_refunds
from linenloop.cli import common as c
from linenloop.cli.common import call_handler

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

od, rf, rp = retail_orders, retail_refunds, retail_pos
pay = retail_order_payments


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "order-add": (
                "place a consumer order at the store tax rate",
                call_handler(
                    od.add_order,
                    "code",
                    "member",
                    "store",
                    "kind",
                    "placed_on",
                    "promised_on",
                    actor=True,
                ),
                c.spec("code! member! store! kind! placed-on! promised-on!"),
            ),
            "order-line-add": (
                "add a priced line while the order is being placed",
                call_handler(
                    od.add_order_line,
                    "code",
                    "service",
                    "description",
                    "qty",
                    "unit",
                    "weight_grams",
                    actor=True,
                    money=(("unit", "unit price"),),
                ),
                c.spec(
                    "=code service! description! qty:int! unit!",
                    "weight-grams:int=0",
                ),
            ),
            "order-show": (
                "one order with lines, payments and amount due",
                call_handler(od.get_order, "code"),
                c.spec("=code"),
            ),
            "order-list": (
                "consumer orders, optionally by store or status",
                call_handler(od.list_orders, "store", "status", "limit"),
                c.spec("store status @limit"),
            ),
            "order-status": (
                "receive, wash (prepaid), ready, collect or cancel",
                call_handler(od.set_order_status, "code", "status", "reason", actor=True),
                c.spec("=code status! reason:default="),
            ),
            "order-pay": (
                "pay by till cash, card or subscription credits",
                call_handler(
                    pay.pay_order,
                    "code",
                    "tender",
                    "amount",
                    "credits",
                    "till",
                    "subscription",
                    "on",
                    "reference",
                    actor=True,
                    money=(("amount", "amount"),),
                ),
                c.spec(
                    "=code tender! on! amount:default=0 credits:int=0",
                    "till:default= subscription:default= reference:default=",
                ),
            ),
            "order-burn": (
                "burn loyalty points as a pre-tax discount",
                call_handler(pay.burn_points, "code", "points", "on", actor=True),
                c.spec("=code points:int! on!"),
            ),
            "refund-open": (
                "request a refund or record an opened chargeback",
                call_handler(
                    rf.open_refund_case,
                    "code",
                    "order",
                    "kind",
                    "amount",
                    "on",
                    "reason",
                    "fee",
                    actor=True,
                    money=(
                        ("amount", "amount"),
                        ("fee", "fee"),
                    ),
                ),
                c.spec("code! order! kind! amount! on! reason! fee:default=0"),
            ),
            "refund-decide": (
                "approve/reject a refund or win/lose a chargeback",
                call_handler(rf.decide_refund_case, "code", "decision", "on", actor=True),
                c.spec("=code decision! on!"),
            ),
            "refund-pay": (
                "pay an approved refund: till cash, card, store credit",
                call_handler(
                    rf.pay_refund,
                    "code",
                    "tender",
                    "on",
                    "till",
                    "reference",
                    actor=True,
                ),
                c.spec("=code tender! on! till:default= reference:default="),
            ),
            "overview": (
                "period overview: trade, tills, liabilities (exit 1 on issues)",
                call_handler(
                    rp.retail_overview,
                    "period_start",
                    "period_end",
                    negative_key="has_issues",
                ),
                c.spec("period-start! period-end!"),
            ),
        },
    )
