"""Attire damage grading, second-person approval, cleaning queue."""

from __future__ import annotations

import pytest

from attire_seed import SECOND, dispatched_booking, returned_booking
from conftest import ACTOR
from linenloop import (
    attire_cleaning,
    attire_damage,
    attire_deposits,
    attire_garments,
    attire_lifecycle,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_damage_charge_is_graded_share_of_replacement(db: Database) -> None:
    dispatched_booking(db)
    attire_lifecycle.return_booking(db, ACTOR, "BK-1", "2027-05-12")
    damage = attire_damage.add_damage(
        db, ACTOR, "DMG-1", "BK-1", "DRESS-1", "moderate", "2027-05-12"
    )
    assert damage["charge_cents"] == 6_000  # 1500 bps of 40,000
    assert damage["status"] == "assessed"
    with pytest.raises(ConflictError, match="not part of booking"):
        attire_damage.add_damage(db, ACTOR, "DMG-2", "BK-1", "SUIT-1", "minor", "2027-05-12")


def test_large_damage_needs_second_person(db: Database) -> None:
    dispatched_booking(db)
    attire_lifecycle.return_booking(db, ACTOR, "BK-1", "2027-05-12")
    # Write-off charges the full 40,000 replacement: above the
    # 25,000 threshold, so sam cannot approve sam's assessment.
    attire_damage.add_damage(db, ACTOR, "DMG-1", "BK-1", "DRESS-1", "write_off", "2027-05-12")
    with pytest.raises(ConflictError, match="second person"):
        attire_damage.approve_damage(db, ACTOR, "DMG-1", "2027-05-13")
    approved = attire_damage.approve_damage(db, SECOND, "DMG-1", "2027-05-13")
    assert approved["approved_by"] == SECOND
    dress = attire_garments.get_garment(db, "DRESS-1")
    assert dress["status"] == "retired"
    assert dress["condition_grade"] == "poor"


def test_approved_damage_downgrades_condition(db: Database) -> None:
    returned_booking(db)
    dress = attire_garments.get_garment(db, "DRESS-1")
    assert dress["condition_grade"] == "good"  # excellent, one rung down
    assert dress["status"] == "cleaning"


def test_settlement_waits_for_undecided_damage(db: Database) -> None:
    dispatched_booking(db)
    attire_lifecycle.return_booking(db, ACTOR, "BK-1", "2027-05-12")
    attire_damage.add_damage(db, ACTOR, "DMG-1", "BK-1", "DRESS-1", "minor", "2027-05-12")
    with pytest.raises(ConflictError, match="undecided damage"):
        attire_deposits.settle_booking(db, ACTOR, "BK-1", "2027-05-13")
    attire_damage.reject_damage(db, SECOND, "DMG-1", "2027-05-13", "pre-existing")
    settled = attire_deposits.settle_booking(db, ACTOR, "BK-1", "2027-05-13")
    assert settled["charges_cents"] == 0
    assert settled["deposit_refunded_cents"] == 20_000


def test_extra_due_when_charges_exceed_deposit(db: Database) -> None:
    dispatched_booking(db)
    # Ten late days would be 40,000 at a tenth of replacement per
    # day, capped at replacement itself; deposit covers 20,000.
    returned = attire_lifecycle.return_booking(db, ACTOR, "BK-1", "2027-05-22")
    assert returned["late_days"] == 10
    assert returned["late_fee_cents"] == 40_000
    settled = attire_deposits.settle_booking(db, ACTOR, "BK-1", "2027-05-23")
    assert settled["deposit_applied_cents"] == 20_000
    assert settled["deposit_refunded_cents"] == 0
    assert settled["extra_due_cents"] == 20_000


def test_cleaning_completion_returns_garment(db: Database) -> None:
    returned_booking(db)
    queue = attire_cleaning.cleaning_queue(db, "2027-05-17")
    assert len(queue) == 1
    assert queue[0]["overdue"] is True
    assert queue[0]["days_overdue"] == 1
    attire_cleaning.move_cleaning(db, ACTOR, "CLN-BK-1-DRESS-1", "in_progress")
    with pytest.raises(StateError, match="explicit date"):
        attire_cleaning.move_cleaning(db, ACTOR, "CLN-BK-1-DRESS-1", "done")
    done = attire_cleaning.move_cleaning(
        db, ACTOR, "CLN-BK-1-DRESS-1", "done", on="2027-05-17", cost_cents=1_200
    )
    assert done["cost_cents"] == 1_200
    assert attire_garments.get_garment(db, "DRESS-1")["status"] == "available"
    assert attire_cleaning.cleaning_queue(db, "2027-05-17") == []


def test_failed_cleaning_sends_garment_to_repair(db: Database) -> None:
    returned_booking(db)
    attire_cleaning.move_cleaning(
        db, ACTOR, "CLN-BK-1-DRESS-1", "failed", on="2027-05-15", cost_cents=300
    )
    assert attire_garments.get_garment(db, "DRESS-1")["status"] == "repair"
    requeued = attire_cleaning.move_cleaning(db, ACTOR, "CLN-BK-1-DRESS-1", "queued")
    assert requeued["completed_on"] == ""
    assert attire_garments.get_garment(db, "DRESS-1")["status"] == "cleaning"
