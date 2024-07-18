"""Plans, credits, locker drops, billing splits."""

from __future__ import annotations

import pytest

from careedu_seed import (
    ACTOR,
    care_home,
    plan_and_subscription,
    resident,
    school,
    student,
)
from linenloop import (
    careedu_billing,
    careedu_credits,
    careedu_lockers,
    careedu_reports,
    careedu_subscriptions,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _school_with_student(db: Database) -> None:
    school(db)
    student(db)
    plan_and_subscription(db)


def test_grant_use_and_rollover_cap(db: Database) -> None:
    _school_with_student(db)
    sub = careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-01", "jan")
    assert sub["credit_balance"] == 10
    careedu_credits.use_credits(db, ACTOR, "SUB-1", 4, "2027-01-10", "wash")
    # Balance 6, rollover cap 3: next grant expires 3, then adds 10.
    sub = careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-31", "feb")
    assert sub["credit_balance"] == 13
    ledger = careedu_credits.list_credit_ledger(db, "SUB-1")
    assert [(r["kind"], r["credits"]) for r in ledger] == [
        ("grant", 10),
        ("use", -4),
        ("expire", -3),
        ("grant", 10),
    ]


def test_credit_refusals(db: Database) -> None:
    _school_with_student(db)
    with pytest.raises(ConflictError, match="per period"):
        careedu_credits.grant_credits(db, ACTOR, "SUB-1", 9, "2027-01-01", "jan")
    careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-01", "jan")
    with pytest.raises(ConflictError, match="holds 10"):
        careedu_credits.use_credits(db, ACTOR, "SUB-1", 11, "2027-01-10", "wash")
    with pytest.raises(ValidationError):
        careedu_credits.use_credits(db, ACTOR, "SUB-1", 1.5, "2027-01-10", "x")  # type: ignore[arg-type]
    with pytest.raises(ConflictError, match="outside subscription"):
        careedu_credits.use_credits(db, ACTOR, "SUB-1", 1, "2027-07-01", "wash")
    quote = careedu_credits.overage_quote(db, "SUB-1", 12)
    assert quote["credits_covered"] == 10
    assert quote["shortfall_credits"] == 2
    assert quote["overage_cents"] == 500


def test_credit_balance_liability_exact(db: Database) -> None:
    _school_with_student(db)
    careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-01", "jan")
    careedu_credits.use_credits(db, ACTOR, "SUB-1", 7, "2027-01-10", "wash")
    balance = careedu_credits.credit_balance(db, "SUB-1")
    assert balance["credit_balance"] == 3
    # 2000c * 3 / 10 credits = 600c exactly.
    assert balance["liability_cents"] == 600
    liability = careedu_reports.credit_liability(db, "SCH-1")
    assert liability["total_liability_cents"] == 600
    assert liability["total_credits"] == 3


def test_one_live_subscription_per_student(db: Database) -> None:
    _school_with_student(db)
    with pytest.raises(ConflictError, match="already holds"):
        careedu_subscriptions.add_subscription(
            db, ACTOR, "SUB-2", "STU-1", "PLAN-1", "2027-02-01", "2027-07-31"
        )
    careedu_subscriptions.set_subscription_status(db, ACTOR, "SUB-1", "cancelled")
    sub = careedu_subscriptions.add_subscription(
        db, ACTOR, "SUB-2", "STU-1", "PLAN-1", "2027-02-01", "2027-07-31"
    )
    assert sub["status"] == "active"


def test_locker_drop_spends_credits_and_pickup_hash(db: Database) -> None:
    _school_with_student(db)
    careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-01", "jan")
    careedu_lockers.add_locker(db, ACTOR, "LOCK-1", "SCH-1", "Block B lobby")
    drop = careedu_lockers.add_drop(
        db, ACTOR, "DROP-1", "STU-1", "LOCK-1", "SUB-1", 2, "4821", "2027-01-12"
    )
    assert drop["status"] == "dropped"
    assert "pickup_code_hash" not in drop
    assert careedu_subscriptions.get_subscription(db, "SUB-1")["credit_balance"] == 8
    lockers = careedu_lockers.list_lockers(db, "SCH-1")
    assert lockers[0]["status"] == "occupied"
    # Occupied locker refuses a second drop.
    with pytest.raises(ConflictError, match="occupied"):
        careedu_lockers.add_drop(
            db, ACTOR, "DROP-2", "STU-1", "LOCK-1", "", 0, "9999", "2027-01-12"
        )
    careedu_lockers.set_drop_status(db, ACTOR, "DROP-1", "in_laundry", "2027-01-13")
    careedu_lockers.set_drop_status(db, ACTOR, "DROP-1", "ready", "2027-01-14")
    with pytest.raises(ConflictError, match="does not match"):
        careedu_lockers.pickup_drop(db, ACTOR, "DROP-1", "0000", "2027-01-15")
    picked = careedu_lockers.pickup_drop(db, ACTOR, "DROP-1", "4821", "2027-01-15")
    assert picked["status"] == "picked_up"
    assert careedu_lockers.list_lockers(db, "SCH-1")[0]["status"] == "available"
    with pytest.raises(StateError):
        careedu_lockers.set_drop_status(db, ACTOR, "DROP-1", "expired", "2027-01-16")


def test_drop_without_credits_rolls_back(db: Database) -> None:
    _school_with_student(db)
    careedu_lockers.add_locker(db, ACTOR, "LOCK-1", "SCH-1", "Lobby")
    with pytest.raises(ConflictError, match="holds 0"):
        careedu_lockers.add_drop(
            db, ACTOR, "DROP-1", "STU-1", "LOCK-1", "SUB-1", 2, "4821", "2027-01-12"
        )
    assert careedu_lockers.list_lockers(db, "SCH-1")[0]["status"] == "available"
    assert careedu_lockers.list_drops(db) == []


def test_billing_split_exact_cents(db: Database) -> None:
    care_home(db)
    resident(db)  # split 4000 bps person
    resident(db, code="RES-2", billing_mode="institution", split_bps=0)
    # 1001c at 40%: person round(400.4)=400, institution remainder 601.
    charge = careedu_billing.add_charge(
        db,
        ACTOR,
        "CHG-1",
        "RES-1",
        "laundry",
        1001,
        "2027-01-01",
        "2027-01-31",
        "jan",
    )
    assert charge["person_cents"] == 400
    assert charge["institution_cents"] == 601
    careedu_billing.add_charge(
        db, ACTOR, "CHG-2", "RES-2", "laundry", 2000, "2027-01-01", "2027-01-31", "jan"
    )
    careedu_billing.add_charge(
        db, ACTOR, "CHG-3", "RES-1", "replacement", 500, "2027-01-01", "2027-01-31", "lost"
    )
    careedu_billing.set_charge_status(db, ACTOR, "CHG-3", "waived", "2027-02-01")
    report = careedu_billing.billing_split_report(db, "CARE-1", "2027-01-01", "2027-01-31")
    assert report["total_cents"] == 3001
    assert report["person_cents"] == 400
    assert report["institution_cents"] == 2601
    assert report["waived_cents"] == 500
    assert report["reconciled"] is True
    statement = careedu_billing.person_statement(db, "RES-1")
    assert statement["open_person_cents"] == 400


def test_charge_period_and_float_refusals(db: Database) -> None:
    care_home(db)
    resident(db)
    with pytest.raises(ConflictError, match="before the person joined"):
        careedu_billing.add_charge(
            db,
            ACTOR,
            "CHG-1",
            "RES-1",
            "laundry",
            100,
            "2026-12-01",
            "2026-12-31",
            "",
        )
    with pytest.raises(ValidationError):
        careedu_billing.add_charge(
            db,
            ACTOR,
            "CHG-1",
            "RES-1",
            "laundry",
            10.5,  # type: ignore[arg-type]
            "2027-01-01",
            "2027-01-31",
            "",
        )


def test_adjust_credits_needs_reason_and_floor(db: Database) -> None:
    _school_with_student(db)
    careedu_credits.grant_credits(db, ACTOR, "SUB-1", 10, "2027-01-01", "jan")
    with pytest.raises(ConflictError, match="reason"):
        careedu_credits.adjust_credits(db, ACTOR, "SUB-1", -2, "2027-01-05", "")
    with pytest.raises(ConflictError, match="below zero"):
        careedu_credits.adjust_credits(db, ACTOR, "SUB-1", -11, "2027-01-05", "correction")
    sub = careedu_credits.adjust_credits(db, ACTOR, "SUB-1", -2, "2027-01-05", "double grant")
    assert sub["credit_balance"] == 8


def test_drop_expiry_frees_locker(db: Database) -> None:
    _school_with_student(db)
    careedu_lockers.add_locker(db, ACTOR, "LOCK-1", "SCH-1", "Lobby")
    careedu_lockers.add_drop(db, ACTOR, "DROP-1", "STU-1", "LOCK-1", "", 0, "4821", "2027-01-12")
    expired = careedu_lockers.set_drop_status(db, ACTOR, "DROP-1", "expired", "2027-01-20")
    assert expired["status"] == "expired"
    assert careedu_lockers.list_lockers(db, "SCH-1")[0]["status"] == "available"
