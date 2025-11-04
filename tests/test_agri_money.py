"""Peak apportionment, soil surcharge split, accommodation charges."""

from __future__ import annotations

import pytest

from agri_seed import (
    SECOND,
    agri_world,
    assessed_charge,
    draft_peak_plan,
    failed_audit,
    occupied_block,
)
from conftest import ACTOR
from linenloop import agri_accommodation, agri_overview, agri_peak, agri_soil
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_peak_uplift_derived_and_capacity_apportioned_exactly(db: Database) -> None:
    agri_world(db)
    draft_peak_plan(db)
    plan = agri_peak.get_plan(db, "PEAK-1")
    # (9000 - 2000) / 2000 = 350% uplift.
    assert plan["uplift_bps"] == 35_000
    assert plan["forecast_pieces"] == 600_006
    with pytest.raises(ConflictError, match="second person"):
        agri_peak.approve_plan(db, ACTOR, "PEAK-1", "2027-06-15")
    approved = agri_peak.approve_plan(db, SECOND, "PEAK-1", "2027-06-15")
    assert approved["allocated_pieces"] == 500_000
    assert approved["shortfall_pieces"] == 100_006
    lines = approved["lines"]
    assert sum(int(line["allocated_pieces"]) for line in lines) == 500_000
    assert sum(int(line["shortfall_pieces"]) for line in lines) == 100_006
    for line in lines:
        assert int(line["allocated_pieces"]) + int(line["shortfall_pieces"]) == int(
            line["forecast_pieces"]
        )


def test_peak_plan_full_cover_allocates_forecast(db: Database) -> None:
    agri_world(db)
    agri_peak.add_plan(
        db,
        ACTOR,
        "PEAK-2",
        "HLD-1",
        "Small peak",
        "2027-harvest",
        "2027-07-01",
        "2027-07-31",
        1000,
        1500,
        999_999,
    )
    agri_peak.add_line(db, ACTOR, "PEAK-2", "2027-07-05", 10_001)
    approved = agri_peak.approve_plan(db, SECOND, "PEAK-2", "2027-06-15")
    assert approved["allocated_pieces"] == 10_001
    assert approved["shortfall_pieces"] == 0
    with pytest.raises(StateError, match="plan-approve"):
        agri_peak.set_plan_status(db, ACTOR, "PEAK-2", "approved")


def test_soil_surcharge_split_exact_and_second_person_decision(db: Database) -> None:
    agri_world(db)
    assessed_charge(db)
    charge = agri_soil.get_charge(db, "SOIL-1")
    base = 101 * 111 + 57 * 333 + 13 * 999
    assert charge["base_cents"] == base
    # 12.5% of base, rounded once.
    assert charge["surcharge_cents"] == (base * 1250 + 5000) // 10000
    assert charge["total_cents"] == base + int(charge["surcharge_cents"])
    lines = charge["lines"]
    assert sum(int(line["surcharge_cents"]) for line in lines) == int(charge["surcharge_cents"])
    assert sum(int(line["total_cents"]) for line in lines) == int(charge["total_cents"])
    with pytest.raises(ConflictError, match="second person"):
        agri_soil.decide_charge(db, ACTOR, "SOIL-1", "approved", "2027-08-02")
    decided = agri_soil.decide_charge(db, SECOND, "SOIL-1", "waived", "2027-08-02")
    assert decided["status"] == "waived"
    assert decided["total_cents"] == charge["total_cents"]


def test_soil_grade_line_unique_and_draft_only(db: Database) -> None:
    agri_world(db)
    agri_soil.add_charge(db, ACTOR, "SOIL-1", "SITE-PACK", "Soil", surcharge_bps=500)
    agri_soil.add_line(db, ACTOR, "SOIL-1", "heavy", 10, 200)
    with pytest.raises(ConflictError, match="already has a heavy line"):
        agri_soil.add_line(db, ACTOR, "SOIL-1", "heavy", 5, 200)
    agri_soil.assess_charge(db, ACTOR, "SOIL-1", "2027-08-01")
    with pytest.raises(StateError, match="draft charge"):
        agri_soil.add_line(db, ACTOR, "SOIL-1", "light", 5, 100)


def test_accommodation_week_charge_derived_and_totals_reconcile(db: Database) -> None:
    agri_world(db)
    occupied_block(db)
    block = agri_accommodation.get_block(db, "BLK-1")
    # 50 beds -> 200 pieces -> 36000; 60 beds -> 240 pieces -> 43200.
    assert block["occupied_bed_weeks"] == 110
    assert block["linen_pieces"] == 440
    assert block["charge_cents"] == 79_200
    with pytest.raises(ValidationError, match="exceeds block"):
        agri_accommodation.record_week(db, ACTOR, "BLK-1", "2027-06-21", 61)
    with pytest.raises(ConflictError, match="already records week"):
        agri_accommodation.record_week(db, ACTOR, "BLK-1", "2027-06-07", 10)


def test_overview_ready_rule(db: Database) -> None:
    agri_world(db)
    occupied_block(db)
    overview = agri_overview.agri_overview(db, "2027-06-20")
    assert overview["ready"] is True
    assert overview["active_headcount"] == 60
    assert overview["active_beds"] == 60
    assert overview["latest_occupied_beds"] == 60
    assert overview["bed_occupancy_bps"] == 10_000
    failed_audit(db)
    draft_peak_plan(db)
    overview = agri_overview.agri_overview(db, "2027-06-20")
    assert overview["corrective_audits"] == 1
    assert overview["draft_peak_plans"] == 1
    assert overview["ready"] is False
