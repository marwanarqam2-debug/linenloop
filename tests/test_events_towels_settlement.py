"""Towel depth and post-event settlement, reconciling exactly."""

from __future__ import annotations

import pytest

from events_seed import (
    ACTOR,
    CHARGES_CENTS,
    DAMAGE_CENTS,
    DEPOSIT_REQUIRED_CENTS,
    LATE_FEE_CENTS,
    LOSS_CENTS,
    RENTAL_CENTS,
    REVIEWER,
    SETTLEMENT_TOTAL_CENTS,
    collected_booking,
    seeded,
    towel_profile,
)
from linenloop import (
    events_bookings,
    events_deposits,
    events_reports,
    events_settlement,
    events_towels,
)
from linenloop.db import Database
from linenloop.errors import LinenloopError


def code_of(exc: pytest.ExceptionInfo[LinenloopError]) -> str:
    return exc.value.code


def test_towel_depth_peak_and_ordinary(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    # 2027-07-12 is a Monday (peak); 2027-07-13 a Tuesday.
    peak = events_towels.towel_depth(db, "GYM-TOWELS", "2027-07-12")
    assert peak["weekday"] == "mon"
    assert peak["is_peak_day"] is True
    assert peak["members"] == 1000
    assert peak["member_source"] == "profile"
    assert peak["average_daily_demand"] == 429
    assert peak["planned_daily_demand"] == 644
    assert peak["required_depth"] == 2126
    assert peak["par_stock"] == 1000
    assert peak["shortfall"] == 1126
    assert peak["has_shortfall"] is True
    ordinary = events_towels.towel_depth(db, "GYM-TOWELS", "2027-07-13")
    assert ordinary["is_peak_day"] is False
    assert ordinary["planned_daily_demand"] == 429
    assert ordinary["required_depth"] == 1416
    assert ordinary["shortfall"] == 416


def test_towel_profile_validation(db: Database) -> None:
    seeded(db)
    with pytest.raises(LinenloopError) as exc:
        events_towels.add_towel_profile(
            db, ACTOR, "P1", "FEST", "TOWEL-E", 100, 2000, 1500, 15000, "mon", 3
        )
    assert code_of(exc) == "validation"
    assert "towel depth belongs" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_towels.add_towel_profile(
            db, ACTOR, "P2", "GYM1", "SHEET-E", 100, 2000, 1500, 15000, "mon", 3
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_towels.add_towel_profile(
            db, ACTOR, "P3", "GYM1", "TOWEL-E", 100, 2000, 1500, 9000, "mon", 3
        )
    assert code_of(exc) == "validation"  # peak below 1.0x is not a peak
    with pytest.raises(LinenloopError) as exc:
        events_towels.add_towel_profile(
            db, ACTOR, "P4", "GYM1", "TOWEL-E", 100, 2000, 1500, 15000, "funday", 3
        )
    assert code_of(exc) == "validation"
    towel_profile(db)
    with pytest.raises(LinenloopError) as exc:
        towel_profile(db)
    assert code_of(exc) == "conflict"


def test_membership_snapshot_rebases_depth(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    snapshot = events_towels.record_membership_snapshot(
        db, ACTOR, "GYM-TOWELS", "2027-07-11", members=1200, visits=400, towels_used=700
    )
    # Actual rate ceil(700000/400)=1750 milli vs profile 1500.
    assert snapshot["actual_towels_per_visit_milli"] == 1750
    assert snapshot["variance_bps"] == 1667
    assert snapshot["member_growth_bps"] == 2000
    depth = events_towels.towel_depth(db, "GYM-TOWELS", "2027-07-12")
    assert depth["members"] == 1200
    assert depth["member_source"] == "snapshot 2027-07-11"
    # Daily ceil(1200*2000*1500/7e6)=ceil(514.28)=515; peak ceil(772.5)=773;
    # required ceil(773*3*1.1)=ceil(2550.9)=2551.
    assert depth["average_daily_demand"] == 515
    assert depth["planned_daily_demand"] == 773
    assert depth["required_depth"] == 2551
    # A date before the snapshot still reads the profile membership.
    earlier = events_towels.towel_depth(db, "GYM-TOWELS", "2027-07-05")
    assert earlier["members"] == 1000


def test_snapshot_validation(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    with pytest.raises(LinenloopError) as exc:
        events_towels.record_membership_snapshot(
            db, ACTOR, "GYM-TOWELS", "2027-07-11", 100, 301, 10
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_towels.record_membership_snapshot(
            db, ACTOR, "GYM-TOWELS", "2027-07-11", 1000, 100, 501
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_towels.record_membership_snapshot(db, ACTOR, "GYM-TOWELS", "2027-07-11", 1000, 0, 5)
    assert code_of(exc) == "validation"
    events_towels.record_membership_snapshot(db, ACTOR, "GYM-TOWELS", "2027-07-11", 1000, 300, 450)
    with pytest.raises(LinenloopError) as exc:
        events_towels.record_membership_snapshot(
            db, ACTOR, "GYM-TOWELS", "2027-07-11", 1000, 300, 450
        )
    assert code_of(exc) == "conflict"


def test_settlement_generation_exact(db: Database) -> None:
    collected_booking(db)
    settlement = events_settlement.generate_settlement(db, ACTOR, "SET-1", "EV-1", "2027-07-12")
    assert settlement["status"] == "draft"
    assert settlement["rental_cents"] == RENTAL_CENTS
    assert settlement["damage_cents"] == DAMAGE_CENTS
    assert settlement["loss_cents"] == LOSS_CENTS
    assert settlement["late_fees_cents"] == LATE_FEE_CENTS
    assert settlement["total_charges_cents"] == SETTLEMENT_TOTAL_CENTS
    assert settlement["deposit_held_cents"] == DEPOSIT_REQUIRED_CENTS
    assert settlement["balance_due_cents"] == SETTLEMENT_TOTAL_CENTS
    assert settlement["reconciled"] is True
    lines = {line["kind"]: line["amount_cents"] for line in settlement["lines"]}
    assert lines["rental"] == RENTAL_CENTS
    assert lines["damage"] + lines["loss"] + lines["late_fee"] == CHARGES_CENTS
    with pytest.raises(LinenloopError) as exc:
        events_settlement.generate_settlement(db, ACTOR, "SET-2", "EV-1", "2027-07-12")
    assert code_of(exc) == "conflict"


def test_settlement_needs_collected_booking(db: Database) -> None:
    seeded(db)
    events_bookings.add_booking(
        db,
        ACTOR,
        "EV-9",
        "FEST",
        "FEST-01",
        "FEST-PACK",
        "x",
        "2027-07-10T12:00",
        "2027-07-10T23:00",
        250,
    )
    with pytest.raises(LinenloopError) as exc:
        events_settlement.generate_settlement(db, ACTOR, "SET-9", "EV-9", "2027-07-12")
    assert code_of(exc) == "state"


def test_finalise_segregation_and_deposit_resolution(db: Database) -> None:
    collected_booking(db)
    events_settlement.generate_settlement(db, ACTOR, "SET-1", "EV-1", "2027-07-12")
    with pytest.raises(LinenloopError) as exc:
        events_settlement.finalise_settlement(db, ACTOR, "SET-1", "2027-07-13")
    assert code_of(exc) == "state"
    assert "another actor" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_settlement.finalise_settlement(db, REVIEWER, "SET-1", "2027-07-13")
    assert code_of(exc) == "state"
    assert "still holds" in str(exc.value)
    events_deposits.forfeit_deposit(
        db, ACTOR, "EV-1", CHARGES_CENTS, "2027-07-12", "F1", "graded harm and late fee"
    )
    events_deposits.release_deposit(db, ACTOR, "EV-1", 32_350, "2027-07-12", "R1")
    final = events_settlement.finalise_settlement(db, REVIEWER, "SET-1", "2027-07-13")
    assert final["status"] == "finalised"
    assert final["finalised_by"] == REVIEWER
    assert final["deposit_held_cents"] == 0
    assert final["deposit_forfeited_cents"] == CHARGES_CENTS
    assert final["deposit_released_cents"] == 32_350
    # Balance is the rent: charges minus forfeited deposit.
    assert final["balance_due_cents"] == RENTAL_CENTS
    assert final["reconciled"] is True
    booking = events_bookings.get_booking(db, "EV-1")
    assert booking["status"] == "settled"
    assert booking["deposit_held_cents"] == 0
    with pytest.raises(LinenloopError) as exc:
        events_settlement.finalise_settlement(db, REVIEWER, "SET-1", "2027-07-14")
    assert code_of(exc) == "state"


def test_overview_reconciles(db: Database) -> None:
    collected_booking(db)
    seeded_towels = events_towels.list_towel_profiles(db)
    assert seeded_towels == []
    overview = events_reports.events_overview(db, "2027-07-01T00:00", "2027-08-01T00:00")
    assert overview["bookings_by_status"] == {"collected": 1}
    assert overview["rental_total_cents"] == RENTAL_CENTS
    assert overview["damage_charges_cents"] == DAMAGE_CENTS
    assert overview["loss_charges_cents"] == LOSS_CENTS
    assert overview["deposit_held_cents"] == DEPOSIT_REQUIRED_CENTS
    assert overview["pieces_delivered"] == 365
    assert overview["pieces_lost"] == 19
    assert overview["pieces_damaged"] == 17
    assert overview["loss_rate_bps"] == 521
    assert overview["damage_rate_bps"] == 466
    assert overview["windows_late"] == 1
    assert overview["collected_unsettled"] == 1
    assert overview["has_issues"] is True


def test_overview_towel_shortfall_and_utilisation(db: Database) -> None:
    seeded(db)
    towel_profile(db)
    overview = events_reports.events_overview(db, "2027-07-01T00:00", "2027-07-13T00:00")
    assert overview["bookings_by_status"] == {}
    assert overview["has_issues"] is True
    shortfalls = overview["towel_shortfalls"]
    assert len(shortfalls) == 1  # type: ignore[arg-type]
    assert shortfalls[0]["profile_code"] == "GYM-TOWELS"  # type: ignore[index]
    utilisation = events_reports.venue_utilisation(
        db, "FEST", "2027-07-10T00:00", "2027-07-11T00:00"
    )
    assert utilisation["live_bookings"] == 0
    assert utilisation["utilisation_bps"] == 0
