"""Attire bookings: conflicts, deposits, lateness, settlement."""

from __future__ import annotations

import pytest

from attire_seed import (
    BK_DEPOSIT_CENTS,
    confirmed_booking,
    dispatched_booking,
    reserved_booking,
    returned_booking,
)
from conftest import ACTOR
from linenloop import (
    attire_bookings,
    attire_deposits,
    attire_garments,
    attire_lifecycle,
    attire_members,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_booking_snapshots_price_and_spends_credits(db: Database) -> None:
    reserved_booking(db)
    booking = attire_bookings.booking_detail(db, "BK-1")
    assert booking["status"] == "reserved"
    assert booking["net_cents"] == 22_000
    assert booking["deposit_cents"] == BK_DEPOSIT_CENTS
    assert booking["season_code"] == "PROM"
    member = attire_members.get_member(db, "MEM-1")
    assert member["credits_balance_cents"] == 2_500
    assert member["credits_spent_cents"] == 5_000


def test_double_booking_and_cleaning_buffer_conflict(db: Database) -> None:
    reserved_booking(db)
    with pytest.raises(ConflictError, match="already promised by booking BK-1"):
        attire_bookings.add_booking(
            db,
            ACTOR,
            "BK-2",
            "CUST-2",
            "2027-05-12",
            "2027-05-13",
            garment_code="DRESS-1",
        )
    # The hire ends 05-12 with a two-day buffer, so 05-14 still
    # collides and 05-15 is the first honest start.
    with pytest.raises(ConflictError, match="already promised"):
        attire_bookings.add_booking(
            db,
            ACTOR,
            "BK-3",
            "CUST-2",
            "2027-05-14",
            "2027-05-15",
            garment_code="DRESS-1",
        )
    later = attire_bookings.add_booking(
        db,
        ACTOR,
        "BK-4",
        "CUST-2",
        "2027-05-15",
        "2027-05-16",
        garment_code="DRESS-1",
    )
    assert later["status"] == "reserved"


def test_ensemble_piece_conflicts_both_ways(db: Database) -> None:
    reserved_booking(db)
    attire_bookings.add_booking(
        db,
        ACTOR,
        "BK-P",
        "CUST-9",
        "2027-10-30",
        "2027-10-31",
        ensemble_code="PIRATE",
    )
    with pytest.raises(ConflictError, match="already promised by booking BK-P"):
        attire_bookings.add_booking(
            db,
            ACTOR,
            "BK-C",
            "CUST-8",
            "2027-11-01",
            "2027-11-01",
            garment_code="COAT-1",
        )


def test_confirm_needs_exact_deposit_held(db: Database) -> None:
    reserved_booking(db)
    with pytest.raises(ConflictError, match="needs a held deposit"):
        attire_lifecycle.confirm_booking(db, ACTOR, "BK-1", "2027-05-01")
    with pytest.raises(ConflictError, match="exactly 20000"):
        attire_deposits.hold_deposit(db, ACTOR, "BK-1", 19_999, "2027-05-01")
    attire_deposits.hold_deposit(db, ACTOR, "BK-1", BK_DEPOSIT_CENTS, "2027-05-01")
    with pytest.raises(ConflictError, match="already holds"):
        attire_deposits.hold_deposit(db, ACTOR, "BK-1", BK_DEPOSIT_CENTS, "2027-05-01")
    confirmed = attire_lifecycle.confirm_booking(db, ACTOR, "BK-1", "2027-05-01")
    assert confirmed["status"] == "confirmed"
    assert confirmed["deposit_balance_cents"] == BK_DEPOSIT_CENTS


def test_cancel_refunds_credits_and_deposit(db: Database) -> None:
    confirmed_booking(db)
    cancelled = attire_lifecycle.cancel_booking(db, ACTOR, "BK-1", "2027-05-02", "event postponed")
    assert cancelled["status"] == "cancelled"
    assert cancelled["deposit_refunded_cents"] == BK_DEPOSIT_CENTS
    assert cancelled["deposit_balance_cents"] == 0
    member = attire_members.get_member(db, "MEM-1")
    assert member["credits_balance_cents"] == 7_500
    assert member["credits_spent_cents"] == 0


def test_dispatch_window_and_rail_state(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(StateError, match="dispatches inside"):
        attire_lifecycle.dispatch_booking(db, ACTOR, "BK-1", "2027-05-09")
    dispatched = attire_lifecycle.dispatch_booking(db, ACTOR, "BK-1", "2027-05-10")
    assert dispatched["status"] == "dispatched"
    assert attire_garments.get_garment(db, "DRESS-1")["status"] == "hired"
    with pytest.raises(StateError, match="cannot cancel"):
        attire_lifecycle.cancel_booking(db, ACTOR, "BK-1", "2027-05-11", "too late")


def test_late_return_fee_and_cleaning_queue(db: Database) -> None:
    dispatched_booking(db)
    returned = attire_lifecycle.return_booking(db, ACTOR, "BK-1", "2027-05-14")
    assert returned["late_days"] == 2
    assert returned["late_fee_cents"] == 8_000
    assert attire_garments.get_garment(db, "DRESS-1")["status"] == "cleaning"
    assert returned["cleaning"][0]["code"] == "CLN-BK-1-DRESS-1"
    assert returned["cleaning"][0]["due_on"] == "2027-05-16"


def test_settlement_applies_and_refunds_exactly(db: Database) -> None:
    returned_booking(db)
    settled = attire_deposits.settle_booking(db, ACTOR, "BK-1", "2027-05-15")
    assert settled["status"] == "settled"
    assert settled["charges_cents"] == 10_000
    assert settled["deposit_applied_cents"] == 10_000
    assert settled["deposit_refunded_cents"] == 10_000
    assert settled["deposit_balance_cents"] == 0
    assert settled["extra_due_cents"] == 0
    ledger = attire_deposits.deposit_ledger(db, "BK-1")
    assert [entry["kind"] for entry in ledger["entries"]] == [
        "held",
        "applied",
        "refunded",
    ]
    assert ledger["reconciled"] is True


def test_no_show_forfeits_stated_amount(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(StateError, match="after the hire start"):
        attire_deposits.no_show_booking(db, ACTOR, "BK-1", "2027-05-10", 5_000)
    result = attire_deposits.no_show_booking(db, ACTOR, "BK-1", "2027-05-11", 5_000)
    assert result["status"] == "no_show"
    assert result["deposit_forfeited_cents"] == 5_000
    assert result["deposit_refunded_cents"] == 15_000
    assert result["deposit_balance_cents"] == 0
    # Credits stay spent: the rail was kept empty.
    assert attire_members.get_member(db, "MEM-1")["credits_balance_cents"] == 2_500
