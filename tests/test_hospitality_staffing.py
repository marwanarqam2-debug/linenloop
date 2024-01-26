"""Season profiles, staffing derivation, gaps and capacity."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from hospitality_seed import (
    OTHER,
    seed_forecast,
    seed_hotel,
    seed_package,
    seed_plan,
    seed_season,
    seed_towel_programme,
)
from linenloop import (
    event_lifecycle,
    event_orders,
    roster,
    season_profiles,
    staff,
    staffing_derive,
    staffing_plans,
    staffing_reports,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import add_plant


def test_profile_activation_rules(db: Database) -> None:
    seed_hotel(db)
    season_profiles.create_profile(
        db, ACTOR, "PEAK-27", "NORTH", "Spring peak", "peak", "2027-03-01", "2027-03-31", 12000
    )
    with pytest.raises(StateError):
        season_profiles.set_profile_status(db, ACTOR, "PEAK-27", "active")
    season_profiles.set_role_standard(
        db, ACTOR, "PEAK-27", "washer_operator", 100, 6000, 1, 10, 480, 2000
    )
    with pytest.raises(StateError) as exc:
        season_profiles.set_profile_status(db, ACTOR, "PEAK-27", "active")
    assert "6000 bps" in exc.value.message
    with pytest.raises(ValidationError):
        season_profiles.set_role_standard(
            db, ACTOR, "PEAK-27", "finisher", 80, 5000, 1, 10, 480, 1800
        )
    season_profiles.set_role_standard(db, ACTOR, "PEAK-27", "finisher", 80, 4000, 1, 10, 480, 1800)
    profile = season_profiles.set_profile_status(db, ACTOR, "PEAK-27", "active")
    assert profile["share_bps_total"] == 10000
    with pytest.raises(StateError):
        season_profiles.set_role_standard(
            db, ACTOR, "PEAK-27", "inspector", 50, 1000, 0, 2, 480, 1500
        )
    with pytest.raises(ValidationError):
        season_profiles.create_profile(
            db, ACTOR, "ZERO", "NORTH", "Zero", "peak", "2027-04-01", "2027-04-30", 0
        )


def test_active_profile_overlap_refused(db: Database) -> None:
    seed_hotel(db)
    seed_season(db)
    season_profiles.create_profile(
        db, ACTOR, "SHOULDER", "NORTH", "Shoulder", "shoulder", "2027-03-15", "2027-04-15", 10000
    )
    season_profiles.set_role_standard(
        db, ACTOR, "SHOULDER", "washer_operator", 100, 10000, 1, 10, 480, 2000
    )
    with pytest.raises(ConflictError) as exc:
        season_profiles.set_profile_status(db, ACTOR, "SHOULDER", "active")
    assert "overlaps active PEAK-27" in exc.value.message


def test_plan_creation_bounds(db: Database) -> None:
    seed_hotel(db)
    seed_season(db)
    with pytest.raises(ValidationError):
        staffing_plans.create_plan(
            db, ACTOR, "PLAN-X", "PEAK-27", "2027-02-01", "2027-03-03", 100, 1000
        )
    with pytest.raises(ValidationError):
        staffing_plans.create_plan(
            db, ACTOR, "PLAN-X", "PEAK-27", "2027-03-01", "2027-03-03", 100, 0
        )
    plan = staffing_plans.create_plan(
        db, ACTOR, "PLAN-1", "PEAK-27", "2027-03-01", "2027-03-03", 1000, 400000
    )
    assert plan["status"] == "draft"
    assert plan["lines"] == []
    with pytest.raises(StateError):
        staffing_plans.approve_plan(db, OTHER, "PLAN-1")


def test_derive_exact_demand_streams_and_crew(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    seed_towel_programme(db)
    seed_plan(db)
    plan = staffing_derive.derive_plan(db, ACTOR, "PLAN-1")
    assert len(plan["lines"]) == 6
    day1 = {line["role"]: line for line in plan["lines"] if line["plan_date"] == "2027-03-01"}
    washer = day1["washer_operator"]
    # Base 1000x1.2=1200, occupancy 195, towels 40, events 0.
    assert washer["base_pieces"] == 1200
    assert washer["occupancy_pieces"] == 195
    assert washer["towel_pieces"] == 40
    assert washer["event_pieces"] == 0
    assert washer["demand_pieces"] == 1435
    assert washer["demand_grams"] == 480000 + 91750 + 12000
    assert washer["required_minutes"] == 517
    assert washer["required_staff"] == 2
    assert washer["planned_staff"] == 2
    assert washer["cost_cents"] == 32000
    finisher = day1["finisher"]
    assert finisher["required_minutes"] == 431
    assert finisher["planned_staff"] == 1
    assert finisher["cost_cents"] == 14400
    days = staffing_reports.plan_days(db, "PLAN-1")
    assert days[0]["over_capacity"] is True
    assert days[0]["capacity_grams"] == 500000
    assert days[0]["utilisation_bps"] == 11675
    gaps = staffing_reports.staffing_gaps(db, "PLAN-1")
    assert gaps["has_gaps"] is True
    assert gaps["over_capacity_days"] == ["2027-03-01", "2027-03-02", "2027-03-03"]


def test_derive_includes_confirmed_events(db: Database) -> None:
    seed_hotel(db)
    seed_package(db)
    event_orders.create_event(
        db,
        ACTOR,
        "EV-M",
        "HTL-01",
        "north",
        "NORTH",
        "March gala",
        "gala",
        "Ballroom",
        "2027-03-02T18:00",
        "2027-03-02T23:00",
        "2027-03-02T14:00",
        "2027-03-03T01:00",
        100,
        package_code="PKG-WED",
    )
    event_lifecycle.confirm_event(db, ACTOR, "EV-M")
    seed_plan(db)
    plan = staffing_derive.derive_plan(db, ACTOR, "PLAN-1")
    day2 = next(
        line
        for line in plan["lines"]
        if line["plan_date"] == "2027-03-02" and line["role"] == "washer_operator"
    )
    assert day2["event_pieces"] == 123
    day1 = next(
        line
        for line in plan["lines"]
        if line["plan_date"] == "2027-03-01" and line["role"] == "washer_operator"
    )
    assert day1["event_pieces"] == 0


def test_roster_gap_against_booked_shifts(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    seed_towel_programme(db)
    staff.add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator", plant_code="NORTH")
    roster.assign_shift(
        db,
        ACTOR,
        "SH-1",
        "WSH-1",
        "washer_operator",
        "2027-03-01T06:00",
        "2027-03-01T14:00",
        break_minutes=30,
        plant_code="NORTH",
    )
    seed_plan(db)
    plan = staffing_derive.derive_plan(db, ACTOR, "PLAN-1")
    washer = next(
        line
        for line in plan["lines"]
        if line["plan_date"] == "2027-03-01" and line["role"] == "washer_operator"
    )
    assert washer["rostered_staff"] == 1
    assert washer["rostered_minutes"] == 450
    assert washer["gap_staff"] == 1


def test_unmet_staff_not_clamped_silently(db: Database) -> None:
    seed_hotel(db)
    season_profiles.create_profile(
        db, ACTOR, "TINY", "NORTH", "Tiny crew", "peak", "2027-03-01", "2027-03-31", 10000
    )
    season_profiles.set_role_standard(
        db, ACTOR, "TINY", "washer_operator", 10, 10000, 1, 2, 480, 2000
    )
    season_profiles.set_profile_status(db, ACTOR, "TINY", "active")
    staffing_plans.create_plan(
        db, ACTOR, "PLAN-T", "TINY", "2027-03-01", "2027-03-01", 10000, 1000000
    )
    plan = staffing_derive.derive_plan(db, ACTOR, "PLAN-T")
    line = plan["lines"][0]
    assert line["required_minutes"] == 60000
    assert line["required_staff"] == 125
    assert line["planned_staff"] == 2
    assert line["unmet_staff"] == 123
    gaps = staffing_reports.staffing_gaps(db, "PLAN-T")
    assert gaps["total_unmet_staff_days"] == 123


def test_plan_approval_publication_supersede(db: Database) -> None:
    seed_hotel(db)
    seed_plan(db)
    staffing_derive.derive_plan(db, ACTOR, "PLAN-1")
    with pytest.raises(StateError):
        staffing_plans.approve_plan(db, ACTOR, "PLAN-1")
    with pytest.raises(StateError):
        staffing_plans.publish_plan(db, OTHER, "PLAN-1")
    staffing_plans.approve_plan(db, OTHER, "PLAN-1")
    published = staffing_plans.publish_plan(db, ACTOR, "PLAN-1")
    assert published["status"] == "published"
    staffing_plans.create_plan(
        db, ACTOR, "PLAN-2", "PEAK-27", "2027-03-02", "2027-03-04", 500, 200000
    )
    staffing_derive.derive_plan(db, ACTOR, "PLAN-2")
    staffing_plans.approve_plan(db, OTHER, "PLAN-2")
    staffing_plans.publish_plan(db, ACTOR, "PLAN-2")
    assert staffing_plans.get_plan(db, "PLAN-1")["status"] == "superseded"
    assert staffing_plans.get_plan(db, "PLAN-2")["status"] == "published"
    with pytest.raises(StateError):
        staffing_derive.derive_plan(db, ACTOR, "PLAN-2")
    summary = staffing_reports.season_summary(db, "PEAK-27")
    assert summary["profile_code"] == "PEAK-27"
    assert len(summary["plans"]) == 2
    assert summary["live_staff_days"] > 0


def test_capacity_unknown_when_undeclared(db: Database) -> None:
    seed_hotel(db)
    add_plant(db, ACTOR, "SOUTH", "South plant")
    season_profiles.create_profile(
        db, ACTOR, "SOUTH-PEAK", "SOUTH", "South peak", "peak", "2027-03-01", "2027-03-31", 10000
    )
    season_profiles.set_role_standard(
        db, ACTOR, "SOUTH-PEAK", "washer_operator", 100, 10000, 1, 10, 480, 2000
    )
    season_profiles.set_profile_status(db, ACTOR, "SOUTH-PEAK", "active")
    staffing_plans.create_plan(
        db, ACTOR, "PLAN-S", "SOUTH-PEAK", "2027-03-01", "2027-03-01", 100, 10000
    )
    staffing_derive.derive_plan(db, ACTOR, "PLAN-S")
    days = staffing_reports.plan_days(db, "PLAN-S")
    assert days[0]["capacity_unknown"] is True
    assert days[0]["capacity_grams"] is None
    assert days[0]["utilisation_bps"] is None
    assert days[0]["over_capacity"] is False
    gaps = staffing_reports.staffing_gaps(db, "PLAN-S")
    assert gaps["capacity_unknown_days"] == ["2027-03-01"]


def test_retire_profile_with_live_plan_refused(db: Database) -> None:
    seed_hotel(db)
    seed_plan(db)
    staffing_derive.derive_plan(db, ACTOR, "PLAN-1")
    staffing_plans.approve_plan(db, OTHER, "PLAN-1")
    with pytest.raises(StateError):
        season_profiles.set_profile_status(db, ACTOR, "PEAK-27", "retired")
    staffing_plans.publish_plan(db, ACTOR, "PLAN-1")
    with pytest.raises(StateError):
        season_profiles.set_profile_status(db, ACTOR, "PEAK-27", "retired")
