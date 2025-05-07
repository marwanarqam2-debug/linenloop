"""Refunds and chargebacks: segregation, caps, clawback, exposure."""

from __future__ import annotations

import pytest

from linenloop import (
    retail_loyalty,
    retail_members,
    retail_order_payments,
    retail_orders,
    retail_pos,
    retail_refunds,
    retail_tills,
)
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from retail_seed import ACTOR, REVIEWER, paid_order, seeded


def test_refund_flow_store_credit_and_clawback(db: Database) -> None:
    paid_order(db)  # MIA holds 19 points; order earned 14
    case = retail_refunds.open_refund_case(
        db, ACTOR, "RF-1", "ORD-1", "refund", 972, "2027-01-08", "one bag late"
    )
    assert case["status"] == "requested"
    with pytest.raises(StateError, match="cannot be decided by its requester"):
        retail_refunds.decide_refund_case(db, ACTOR, "RF-1", "approved", "2027-01-08")
    retail_refunds.decide_refund_case(db, REVIEWER, "RF-1", "approved", "2027-01-08")
    paid = retail_refunds.pay_refund(db, ACTOR, "RF-1", "store_credit", "2027-01-09")
    assert paid["status"] == "paid"
    assert paid["points_clawed_back"] == 3  # floor(14 * 972 / 3888)
    order = retail_orders.get_order(db, "ORD-1")
    assert order["refunded_cents"] == 972
    assert order["net_paid_cents"] == 2_916
    member = retail_members.get_member(db, "MIA")
    assert member["points_balance"] == 19 - 3 + 972  # store credit at 1pt/cent
    statement = retail_loyalty.loyalty_statement(db, "MIA")
    assert statement["reconciled"] is True


def test_cash_refund_leaves_through_till(db: Database) -> None:
    paid_order(db)
    retail_refunds.open_refund_case(
        db, ACTOR, "RF-2", "ORD-1", "refund", 488, "2027-01-08", "damaged shirt"
    )
    retail_refunds.decide_refund_case(db, REVIEWER, "RF-2", "approved", "2027-01-08")
    with pytest.raises(ValidationError, match="names the open till"):
        retail_refunds.pay_refund(db, ACTOR, "RF-2", "cash", "2027-01-09")
    retail_refunds.pay_refund(db, ACTOR, "RF-2", "cash", "2027-01-09", till_code="TILL-1")
    statement = retail_tills.till_statement(db, "TILL-1")
    assert statement["cash_refunds_cents"] == 488
    assert statement["expected_cash_cents"] == 8_288 - 488


def test_case_exposure_capped_at_amount_paid(db: Database) -> None:
    paid_order(db)
    retail_refunds.open_refund_case(
        db, ACTOR, "RF-3", "ORD-1", "refund", 3_000, "2027-01-08", "most of it"
    )
    with pytest.raises(ValidationError, match="exceeds the 888 cents"):
        retail_refunds.open_refund_case(
            db,
            ACTOR,
            "CB-3",
            "ORD-1",
            "chargeback",
            889,
            "2027-01-09",
            "scheme",
            fee_cents=1_500,
        )
    # Rejection frees the exposure again.
    retail_refunds.decide_refund_case(db, REVIEWER, "RF-3", "rejected", "2027-01-09")
    case = retail_refunds.open_refund_case(
        db,
        ACTOR,
        "CB-3",
        "ORD-1",
        "chargeback",
        889,
        "2027-01-09",
        "scheme",
        fee_cents=1_500,
    )
    assert case["status"] == "opened"


def test_chargeback_lost_counts_amount_fee_separate(db: Database) -> None:
    seeded(db)
    retail_orders.add_order(
        db, ACTOR, "ORD-9", "MIA", "NORTH", "dry_clean", "2027-01-05", "2027-01-08"
    )
    retail_orders.add_order_line(db, ACTOR, "ORD-9", "dry_clean", "Coats", 1, 9_259)
    # 9259 + 8% tax (741) = 10,000 exactly; earn is 100 points.
    order = retail_orders.get_order(db, "ORD-9")
    assert order["tax_cents"] == 741
    assert order["total_cents"] == 10_000
    retail_order_payments.pay_order(
        db, ACTOR, "ORD-9", "card", 10_000, 0, "", "", "2027-01-05", "card-9"
    )
    retail_refunds.open_refund_case(
        db,
        ACTOR,
        "CB-1",
        "ORD-9",
        "chargeback",
        4_000,
        "2027-01-20",
        "cardholder dispute",
        fee_cents=1_500,
    )
    with pytest.raises(ValidationError, match="won or lost"):
        retail_refunds.decide_refund_case(db, REVIEWER, "CB-1", "approved", "2027-01-21")
    lost = retail_refunds.decide_refund_case(db, REVIEWER, "CB-1", "lost", "2027-01-25")
    assert lost["status"] == "lost"
    assert lost["fee_cents"] == 1_500
    assert lost["points_clawed_back"] == 40  # floor(100 * 4000 / 10000)
    order = retail_orders.get_order(db, "ORD-9")
    assert order["refunded_cents"] == 4_000  # fee never netted into refunded
    assert retail_members.get_member(db, "MIA")["points_balance"] == 60


def test_overview_reconciles_and_flags_issues(db: Database) -> None:
    paid_order(db)
    retail_tills.till_movement(db, ACTOR, "TILL-1", "drop", 5_000, "2027-01-05", "DROP-1")
    retail_tills.close_till(db, ACTOR, "TILL-1", 3_238, "2027-01-05", "50 short")
    retail_refunds.open_refund_case(
        db,
        ACTOR,
        "CB-7",
        "ORD-1",
        "chargeback",
        500,
        "2027-01-20",
        "dispute",
        fee_cents=1_500,
    )
    overview = retail_pos.retail_overview(db, "2027-01-01", "2027-01-31")
    assert overview["orders"] == 1
    assert overview["subtotal_cents"] == 3_600
    assert overview["tax_cents"] == 288
    assert overview["paid_cents"] == 3_888
    assert overview["cycle_revenue_cents"] == 2_300
    assert overview["cycle_cash_cents"] == 1_800
    assert overview["cycle_card_cents"] == 500
    assert overview["till_variance_cents"] == -50
    assert overview["variance_tills"] == 1
    assert overview["credits_outstanding"] == 6
    assert overview["points_outstanding"] == 19
    assert overview["open_chargebacks"] == 1
    assert overview["chargeback_exposure_cents"] == 2_000
    assert overview["has_issues"] is True
