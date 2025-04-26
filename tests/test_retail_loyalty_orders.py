"""Loyalty tiers/ledger and consumer order lifecycle arithmetic."""

from __future__ import annotations

import pytest

from linenloop import (
    retail_loyalty,
    retail_members,
    retail_order_payments,
    retail_orders,
    retail_stores,
)
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from retail_seed import ACTOR, ORDER_TOTAL_CENTS, paid_order, seeded, subscribed


def test_order_totals_tax_and_split_payment_exact(db: Database) -> None:
    paid_order(db)
    order = retail_orders.get_order(db, "ORD-1")
    assert order["subtotal_cents"] == 3_600
    assert order["tax_bps"] == 800
    assert order["tax_cents"] == 288
    assert order["total_cents"] == ORDER_TOTAL_CENTS
    assert order["paid_cents"] == ORDER_TOTAL_CENTS
    assert order["credits_used"] == 4
    assert order["points_earned"] == 14  # cash part only; credits earn nothing
    assert order["amount_due_cents"] == 0
    assert order["paid_in_full"] is True
    member = retail_members.get_member(db, "MIA")
    assert member["points_balance"] == 19  # 5 dryer + 14 order cash
    assert member["lifetime_points"] == 19
    assert member["tier"] == "bronze"


def test_order_lifecycle_requires_prepayment(db: Database) -> None:
    subscribed(db)
    retail_orders.add_order(
        db, ACTOR, "ORD-2", "MIA", "NORTH", "dry_clean", "2027-01-05", "2027-01-08"
    )
    with pytest.raises(StateError, match="no lines"):
        retail_orders.set_order_status(db, ACTOR, "ORD-2", "received")
    retail_orders.add_order_line(db, ACTOR, "ORD-2", "dry_clean", "Suit", 1, 1_500)
    retail_orders.set_order_status(db, ACTOR, "ORD-2", "received")
    with pytest.raises(StateError, match="still owes 1620 cents"):
        retail_orders.set_order_status(db, ACTOR, "ORD-2", "washing")
    retail_order_payments.pay_order(
        db, ACTOR, "ORD-2", "card", 1_620, 0, "", "", "2027-01-05", "card-9"
    )
    for status in ("washing", "ready", "collected"):
        order = retail_orders.set_order_status(db, ACTOR, "ORD-2", status)
    assert order["status"] == "collected"
    with pytest.raises(StateError, match="cannot move"):
        retail_orders.set_order_status(db, ACTOR, "ORD-2", "cancelled", "too late")


def test_overpayment_and_credit_overpay_refused(db: Database) -> None:
    subscribed(db)
    retail_orders.add_order(
        db, ACTOR, "ORD-3", "MIA", "NORTH", "wash_fold", "2027-01-05", "2027-01-07"
    )
    retail_orders.add_order_line(db, ACTOR, "ORD-3", "wash_fold", "Bag", 1, 1_000)
    # Total is 1,080c; two credits are worth 1,200c.
    with pytest.raises(ValidationError, match="spend fewer credits"):
        retail_order_payments.pay_order(
            db, ACTOR, "ORD-3", "credits", 0, 2, "", "SUB-1", "2027-01-05"
        )
    with pytest.raises(ValidationError, match="exceeds the 1080 cents due"):
        retail_order_payments.pay_order(
            db, ACTOR, "ORD-3", "card", 1_081, 0, "", "", "2027-01-05", "card-3"
        )
    with pytest.raises(ValidationError, match="processor reference"):
        retail_order_payments.pay_order(db, ACTOR, "ORD-3", "card", 1_080, 0, "", "", "2027-01-05")


def test_points_burn_discounts_before_tax_with_caps(db: Database) -> None:
    subscribed(db)
    retail_loyalty.adjust_points(db, ACTOR, "MIA", 2_000, "2027-01-05", "G-1", "welcome grant")
    retail_orders.add_order(
        db, ACTOR, "ORD-4", "MIA", "NORTH", "wash_fold", "2027-01-05", "2027-01-07"
    )
    retail_orders.add_order_line(db, ACTOR, "ORD-4", "wash_fold", "Bags", 2, 1_800)
    with pytest.raises(ValidationError, match="whole hundreds"):
        retail_order_payments.burn_points(db, ACTOR, "ORD-4", 550, "2027-01-05")
    with pytest.raises(ValidationError, match="1800-cent cap"):
        retail_order_payments.burn_points(db, ACTOR, "ORD-4", 1_900, "2027-01-05")
    order = retail_order_payments.burn_points(db, ACTOR, "ORD-4", 1_000, "2027-01-05")
    assert order["discount_cents"] == 1_000
    assert order["tax_cents"] == 208  # 8% of (3600 - 1000)
    assert order["total_cents"] == 2_808
    statement = retail_loyalty.loyalty_statement(db, "MIA")
    assert statement["burned_points"] == 1_000
    assert statement["points_balance"] == 1_005  # 5 earned + 2000 grant - 1000
    assert statement["lifetime_points"] == 5  # goodwill never buys a tier
    assert statement["reconciled"] is True


def test_tier_multiplier_scales_earn(db: Database) -> None:
    seeded(db)
    retail_stores.add_store(db, ACTOR, "SOUTH", "Southgate", tax_bps=0)
    retail_members.add_member(db, ACTOR, "GOLDIE", "Goldie")
    retail_orders.add_order(
        db, ACTOR, "BIG-1", "GOLDIE", "SOUTH", "mixed", "2027-01-05", "2027-01-09"
    )
    retail_orders.add_order_line(db, ACTOR, "BIG-1", "wash_fold", "Hotel bags", 1, 500_000)
    paid = retail_order_payments.pay_order(
        db, ACTOR, "BIG-1", "card", 500_000, 0, "", "", "2027-01-05", "card-big"
    )
    assert paid["points_earned_this_payment"] == 5_000
    member = retail_members.get_member(db, "GOLDIE")
    assert member["tier"] == "gold"
    assert member["earn_multiplier_bps"] == 15_000
    assert member["next_tier"] == "platinum"
    assert member["points_to_next_tier"] == 10_000
    retail_orders.add_order(
        db, ACTOR, "BIG-2", "GOLDIE", "SOUTH", "mixed", "2027-01-06", "2027-01-09"
    )
    retail_orders.add_order_line(db, ACTOR, "BIG-2", "press", "Pressing", 1, 10_000)
    paid = retail_order_payments.pay_order(
        db, ACTOR, "BIG-2", "card", 10_000, 0, "", "", "2027-01-06", "card-big-2"
    )
    assert paid["points_earned_this_payment"] == 150  # 100 base x 1.5 gold


def test_points_expire_only_after_inactivity(db: Database) -> None:
    subscribed(db)  # MIA earned 5 points on 2027-01-04
    result = retail_loyalty.expire_points(db, ACTOR, "MIA", "2027-06-01", 365)
    assert result["expired_points"] == 0
    assert result["last_earn_on"] == "2027-01-04"
    result = retail_loyalty.expire_points(db, ACTOR, "MIA", "2028-01-05", 365)
    assert result["expired_points"] == 5
    assert result["points_balance"] == 0
    statement = retail_loyalty.loyalty_statement(db, "MIA")
    assert statement["expired_points"] == 5
    assert statement["reconciled"] is True


def test_member_close_blocked_by_points_and_subscription(db: Database) -> None:
    subscribed(db)
    with pytest.raises(StateError, match="still holds 5 points"):
        retail_members.set_member_status(db, ACTOR, "MIA", "closed")
