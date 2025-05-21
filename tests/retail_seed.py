"""Shared seeding for the retail and consumer tests, in one place.

Everything seeds through the real domain paths, so the figures are
the ones production code produces:

* store NORTH taxes consumer orders at 800 bps; washer W1 sells a
  450c cycle (18 quarters), dryer D1 a 250c cycle;
* till TILL-1 opens with a 5,000c float, takes 4 cash washer
  cycles (1,800c, 72 coins) and 2 card dryer cycles for member
  MIA (500c, 5 points earned);
* plan FAMILY is 4,900c per 30 days for 10 credits worth 600c
  each, rollover capped at 3; MIA's SUB-1 starts 2027-01-04;
* order ORD-1 is two 1,800c wash-fold bags: subtotal 3,600c, tax
  288c, total 3,888c, paid with 4 credits (2,400c) and 1,488c
  till cash (14 points), leaving 6 credits and till expected
  cash of 5,000 + 1,800 + 1,488 = 8,288c before any drop.
"""

from __future__ import annotations

from linenloop import (
    retail_members,
    retail_order_payments,
    retail_orders,
    retail_plans,
    retail_pos,
    retail_stores,
    retail_subscriptions,
    retail_tills,
)
from linenloop.db import Database

ACTOR = "sam"
REVIEWER = "rue"
ORDER_TOTAL_CENTS = 3_888
TILL_EXPECTED_CENTS = 8_288


def store_and_machines(db: Database) -> None:
    retail_stores.add_store(db, ACTOR, "NORTH", "Northgate Laundrette", tax_bps=800)
    retail_stores.add_machine(db, ACTOR, "W1", "NORTH", "washer", 9_000, 450, 30)
    retail_stores.add_machine(db, ACTOR, "D1", "NORTH", "dryer", 9_000, 250, 40)


def member_and_plan(db: Database) -> None:
    retail_members.add_member(db, ACTOR, "MIA", "Mia Chen", email="mia@example.com")
    retail_plans.add_plan(
        db,
        ACTOR,
        "FAMILY",
        "Family wash-fold",
        4_900,
        30,
        10,
        600,
        rollover_cap_credits=3,
    )


def seeded(db: Database) -> None:
    store_and_machines(db)
    member_and_plan(db)


def open_till_with_sales(db: Database) -> None:
    seeded(db)
    retail_tills.open_till(db, ACTOR, "TILL-1", "NORTH", "2027-01-04", 5_000)
    retail_pos.record_cycle_sale(db, ACTOR, "W1", "TILL-1", 4, "cash", "2027-01-04")
    retail_pos.record_cycle_sale(
        db,
        ACTOR,
        "D1",
        "TILL-1",
        2,
        "card",
        "2027-01-04",
        member_code="MIA",
        reference="card-1",
    )


def subscribed(db: Database) -> None:
    open_till_with_sales(db)
    retail_subscriptions.add_subscription(
        db, ACTOR, "SUB-1", "MIA", "FAMILY", "NORTH", "2027-01-04"
    )


def paid_order(db: Database) -> None:
    subscribed(db)
    retail_orders.add_order(
        db, ACTOR, "ORD-1", "MIA", "NORTH", "wash_fold", "2027-01-05", "2027-01-07"
    )
    retail_orders.add_order_line(
        db, ACTOR, "ORD-1", "wash_fold", "Two bags", 2, 1_800, weight_grams=9_000
    )
    retail_order_payments.pay_order(db, ACTOR, "ORD-1", "credits", 0, 4, "", "SUB-1", "2027-01-05")
    retail_order_payments.pay_order(
        db, ACTOR, "ORD-1", "cash", 1_488, 0, "TILL-1", "", "2027-01-05"
    )
