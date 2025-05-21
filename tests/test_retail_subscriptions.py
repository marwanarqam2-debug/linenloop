"""Wash-and-fold subscriptions: grants, rollover, expiry, credits."""

from __future__ import annotations

import pytest

from linenloop import retail_plans, retail_subscriptions
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from retail_seed import ACTOR, paid_order, seeded, subscribed


def test_subscribe_grants_first_period_and_states_charge(db: Database) -> None:
    subscribed(db)
    statement = retail_subscriptions.credit_statement(db, "SUB-1")
    assert statement["credits_balance"] == 10
    assert statement["granted_credits"] == 10
    assert statement["period_start"] == "2027-01-04"
    assert statement["period_end"] == "2027-02-03"
    assert statement["reconciled"] is True


def test_renewal_rolls_over_to_cap_and_expires_excess(db: Database) -> None:
    paid_order(db)  # 4 credits used, 6 remain, cap is 3
    renewed = retail_subscriptions.renew_subscription(db, ACTOR, "SUB-1", "2027-02-03")
    assert renewed["rolled_over_credits"] == 3
    assert renewed["expired_credits"] == 3
    assert renewed["granted_credits"] == 10
    assert renewed["credits_balance"] == 13
    assert renewed["period_start"] == "2027-02-03"
    assert renewed["period_end"] == "2027-03-05"
    assert renewed["charge_cents"] == 4_900
    statement = retail_subscriptions.credit_statement(db, "SUB-1")
    assert statement["granted_credits"] == 20
    assert statement["used_credits"] == 4
    assert statement["expired_credits"] == 3
    assert statement["ledger_balance"] == 13
    assert statement["reconciled"] is True


def test_renewal_before_period_end_refused(db: Database) -> None:
    subscribed(db)
    with pytest.raises(ValidationError, match="double-grant"):
        retail_subscriptions.renew_subscription(db, ACTOR, "SUB-1", "2027-02-02")


def test_late_renewal_buys_no_free_days(db: Database) -> None:
    subscribed(db)
    renewed = retail_subscriptions.renew_subscription(db, ACTOR, "SUB-1", "2027-02-20")
    # Period advances from the old end, not the renewal date.
    assert renewed["period_start"] == "2027-02-03"
    assert renewed["period_end"] == "2027-03-05"
    assert renewed["rolled_over_credits"] == 3
    assert renewed["expired_credits"] == 7


def test_pause_freezes_and_cancel_expires_balance(db: Database) -> None:
    subscribed(db)
    retail_subscriptions.set_subscription_status(db, ACTOR, "SUB-1", "paused", "2027-01-10")
    with pytest.raises(StateError, match="only active ones renew"):
        retail_subscriptions.renew_subscription(db, ACTOR, "SUB-1", "2027-02-03")
    retail_subscriptions.set_subscription_status(db, ACTOR, "SUB-1", "active", "2027-01-12")
    with pytest.raises(ValidationError, match="needs a reason"):
        retail_subscriptions.set_subscription_status(db, ACTOR, "SUB-1", "cancelled", "2027-01-15")
    cancelled = retail_subscriptions.set_subscription_status(
        db, ACTOR, "SUB-1", "cancelled", "2027-01-15", "moving away"
    )
    assert cancelled["credits_balance"] == 0
    statement = retail_subscriptions.credit_statement(db, "SUB-1")
    assert statement["expired_credits"] == 10
    assert statement["reconciled"] is True


def test_credit_adjust_signed_with_reason_and_floor(db: Database) -> None:
    subscribed(db)
    statement = retail_subscriptions.adjust_credits(
        db, ACTOR, "SUB-1", 2, "2027-01-06", "GOOD-1", "machine ate a bag"
    )
    assert statement["credits_balance"] == 12
    with pytest.raises(ValidationError, match="overdraw"):
        retail_subscriptions.adjust_credits(
            db, ACTOR, "SUB-1", -13, "2027-01-06", "FIX-1", "correction"
        )
    with pytest.raises(ValidationError, match="needs a reason"):
        retail_subscriptions.adjust_credits(db, ACTOR, "SUB-1", 1, "2027-01-06", "X-1", "")


def test_plan_rollover_cap_and_retirement(db: Database) -> None:
    seeded(db)
    with pytest.raises(StateError, match="exceeds the 4 credits"):
        retail_plans.add_plan(db, ACTOR, "MINI", "Mini", 1_900, 30, 4, 500, rollover_cap_credits=5)
    retail_plans.retire_plan(db, ACTOR, "FAMILY")
    with pytest.raises(StateError, match="new subscriptions need it active"):
        retail_subscriptions.add_subscription(
            db, ACTOR, "SUB-9", "MIA", "FAMILY", "NORTH", "2027-01-04"
        )
