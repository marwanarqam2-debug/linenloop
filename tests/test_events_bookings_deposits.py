"""Bookings and deposits: confirmation gates and exact reconciliation."""

from __future__ import annotations

import pytest

from events_seed import (
    ACTOR,
    CHARGES_CENTS,
    DEPOSIT_REQUIRED_CENTS,
    RENTAL_CENTS,
    collected_booking,
    confirmed_booking,
    draft_booking,
    seeded,
)
from linenloop import events_bookings, events_deposits, events_venues
from linenloop.customers import set_customer_status
from linenloop.db import Database
from linenloop.errors import LinenloopError


def code_of(exc: pytest.ExceptionInfo[LinenloopError]) -> str:
    return exc.value.code


def test_booking_snapshots_package(db: Database) -> None:
    draft_booking(db)
    booking = events_bookings.get_booking(db, "EV-1")
    assert booking["status"] == "draft"
    assert booking["venue_code"] == "FEST"
    assert booking["rental_total_cents"] == RENTAL_CENTS
    assert booking["deposit_required_cents"] == DEPOSIT_REQUIRED_CENTS
    assert booking["deposit_shortfall_cents"] == DEPOSIT_REQUIRED_CENTS
    lines = {line["item_code"]: line for line in booking["lines"]}
    assert lines["TOWEL-E"]["planned_qty"] == 100
    assert lines["TOWEL-E"]["unit_replacement_cents"] == 800
    assert lines["NAPKIN-E"]["planned_qty"] == 250
    assert [row["code"] for row in events_bookings.list_bookings(db, venue_code="FEST")] == ["EV-1"]
    assert events_bookings.list_bookings(db, status="confirmed") == []


def test_booking_creation_refusals(db: Database) -> None:
    seeded(db)
    base = ("FEST", "FEST-01", "FEST-PACK", "x")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db, ACTOR, "EV-A", *base, "2027-07-10T23:00", "2027-07-10T12:00", 250
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db, ACTOR, "EV-B", *base, "2027-07-10T12:00", "2027-08-20T12:00", 250
        )
    assert code_of(exc) == "validation"
    assert "at most 31 days" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db, ACTOR, "EV-C", *base, "2027-07-10T12:00", "2027-07-10T23:00", 5001
        )
    assert code_of(exc) == "validation"
    assert "exceeds venue" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db,
            ACTOR,
            "EV-D",
            "GYM1",
            "FEST-01",
            "FEST-PACK",
            "x",
            "2027-07-10T12:00",
            "2027-07-10T23:00",
            250,
        )
    assert code_of(exc) == "validation"
    assert "not a gym venue" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db, ACTOR, "EV-E", *base, "2027-07-10T12:00", "2027-07-10T23:00", 50
        )
    assert code_of(exc) == "state"  # below package minimum


def test_booking_needs_active_venue_and_customer(db: Database) -> None:
    seeded(db)
    events_venues.set_venue_status(db, ACTOR, "FEST", "suspended")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db,
            ACTOR,
            "EV-A",
            "FEST",
            "FEST-01",
            "FEST-PACK",
            "x",
            "2027-07-10T12:00",
            "2027-07-10T23:00",
            250,
        )
    assert code_of(exc) == "state"
    events_venues.set_venue_status(db, ACTOR, "FEST", "active")
    set_customer_status(db, ACTOR, "FEST-01", "suspended")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db,
            ACTOR,
            "EV-B",
            "FEST",
            "FEST-01",
            "FEST-PACK",
            "x",
            "2027-07-10T12:00",
            "2027-07-10T23:00",
            250,
        )
    assert code_of(exc) == "state"


def test_confirm_needs_full_deposit(db: Database) -> None:
    draft_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "confirmed")
    assert code_of(exc) == "state"
    assert "required deposit" in str(exc.value)
    events_deposits.hold_deposit(db, ACTOR, "EV-1", 49_499, "2027-07-01", "H1")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "confirmed")
    assert code_of(exc) == "state"
    events_deposits.hold_deposit(db, ACTOR, "EV-1", 1, "2027-07-01", "H2")
    booking = events_bookings.set_booking_status(db, ACTOR, "EV-1", "confirmed")
    assert booking["status"] == "confirmed"
    assert booking["deposit_shortfall_cents"] == 0


def test_confirm_refuses_overlap_and_hold(db: Database) -> None:
    confirmed_booking(db)
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-2",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "Second",
        "2027-07-10T18:00",
        "2027-07-11T02:00",
        250,
    )
    events_deposits.hold_deposit(db, ACTOR, "EV-2", DEPOSIT_REQUIRED_CENTS, "2027-07-01", "H2")
    conflicts = events_bookings.schedule_conflicts(db, "EV-2")
    assert conflicts["has_conflicts"] is True
    assert [row["code"] for row in conflicts["overlapping_bookings"]] == ["EV-1"]  # type: ignore[union-attr]
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-2", "confirmed")
    assert code_of(exc) == "conflict"
    # A hold may not be laid over the live booking either.
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue_hold(
            db,
            ACTOR,
            "HOLD-X",
            "FEST",
            "exclusive_use",
            "2027-07-10T00:00",
            "2027-07-11T00:00",
            "sponsor day",
        )
    assert code_of(exc) == "conflict"
    # Touching endpoints do not collide: EV-3 starts as EV-1 ends.
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-3",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "After",
        "2027-07-10T23:00",
        "2027-07-11T06:00",
        250,
    )
    assert events_bookings.schedule_conflicts(db, "EV-3")["has_conflicts"] is False


def test_hold_cap_and_validation(db: Database) -> None:
    draft_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_deposits.hold_deposit(
            db, ACTOR, "EV-1", DEPOSIT_REQUIRED_CENTS + 1, "2027-07-01", "H1"
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.hold_deposit(db, ACTOR, "EV-1", 0, "2027-07-01", "H1")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.hold_deposit(db, ACTOR, "EV-1", 100, "01/07/2027", "H1")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.hold_deposit(db, ACTOR, "EV-1", 100.5, "2027-07-01", "H1")  # type: ignore[arg-type]
    assert code_of(exc) == "validation"
    statement = events_deposits.hold_deposit(db, ACTOR, "EV-1", 10_000, "2027-07-01", "H1")
    assert statement["holds_cents"] == 10_000
    assert statement["ledger_held_cents"] == 10_000
    assert statement["reconciled"] is True


def test_release_rules_before_and_after_count(db: Database) -> None:
    draft_booking(db)
    events_deposits.hold_deposit(db, ACTOR, "EV-1", 10_000, "2027-07-01", "H1")
    # A draft may withdraw its deposit in full.
    statement = events_deposits.release_deposit(db, ACTOR, "EV-1", 10_000, "2027-07-02", "R1")
    assert statement["ledger_held_cents"] == 0
    assert statement["releases_cents"] == 10_000


def test_release_and_forfeit_caps_after_collection(db: Database) -> None:
    collected_booking(db)
    booking = events_bookings.get_booking(db, "EV-1")
    assert booking["charges_total_cents"] == CHARGES_CENTS
    # Releasable = held - charges = 49500 - 17150 = 32350.
    with pytest.raises(LinenloopError) as exc:
        events_deposits.release_deposit(db, ACTOR, "EV-1", 32_351, "2027-07-12", "R1")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.forfeit_deposit(
            db, ACTOR, "EV-1", CHARGES_CENTS + 1, "2027-07-12", "F1", "harm"
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.forfeit_deposit(db, ACTOR, "EV-1", 100, "2027-07-12", "F1", "")
    assert code_of(exc) == "validation"
    statement = events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", CHARGES_CENTS, "2027-07-12", "F1", "graded harm and late fee"
    )
    assert statement["forfeits_cents"] == CHARGES_CENTS
    assert statement["charges_outstanding_cents"] == 0
    assert statement["ledger_held_cents"] == 32_350
    statement = events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    assert statement["ledger_held_cents"] == 0
    assert statement["holds_cents"] == DEPOSIT_REQUIRED_CENTS
    assert statement["reconciled"] is True
    assert len(statement["movements"]) == 3  # type: ignore[arg-type]


def test_forfeit_needs_collection_count(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_deposits.forfeit_deposit(db, ACTOR, "EV-1", 100, "2027-07-12", "F1", "harm")
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_deposits.release_deposit(db, ACTOR, "EV-1", 100, "2027-07-12", "R1")
    assert code_of(exc) == "state"


def test_cancel_needs_deposit_released_and_reason(db: Database) -> None:
    draft_booking(db)
    events_deposits.hold_deposit(db, ACTOR, "EV-1", 5_000, "2027-07-01", "H1")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "cancelled", reason="rain")
    assert code_of(exc) == "state"
    events_deposits.release_deposit(db, ACTOR, "EV-1", 5_000, "2027-07-02", "R1")
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "cancelled")
    assert code_of(exc) == "validation"
    booking = events_bookings.set_booking_status(
        db, ACTOR, "EV-1", "cancelled", reason="site flooded"
    )
    assert booking["status"] == "cancelled"
    assert booking["cancelled_reason"] == "site flooded"
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "confirmed")
    assert code_of(exc) == "state"


def test_illegal_transitions_are_state_errors(db: Database) -> None:
    draft_booking(db)
    for target in ("delivered", "in_progress", "collected", "settled", "draft"):
        with pytest.raises(LinenloopError) as exc:
            events_bookings.set_booking_status(db, ACTOR, "EV-1", target)
        assert code_of(exc) == "state", target
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "exploded")
    assert code_of(exc) == "validation"
