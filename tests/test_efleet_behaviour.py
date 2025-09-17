"""Electric-fleet behaviour: registry, planning, battery, wellbeing."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from efleet_seed import efleet_world, night_session
from linenloop import (
    efleet_battery,
    efleet_carbon,
    efleet_charging,
    efleet_planning,
    efleet_registry,
    efleet_tariffs,
    efleet_wellbeing,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError


def test_registry_guards(db: Database) -> None:
    efleet_world(db)
    # A vehicle carries at most one live EV record.
    with pytest.raises(ConflictError, match="already has live ev"):
        efleet_registry.add_ev(
            db,
            ACTOR,
            "EV-9",
            "VAN-1",
            "Duplicate",
            "ccs",
            60_000,
            54_000,
            200_000,
            270,
            50_000,
        )
    # Usable window may not exceed nameplate; unknown vehicle refused.
    with pytest.raises(ValidationError, match="exceeds battery"):
        efleet_registry.add_ev(
            db,
            ACTOR,
            "EV-9",
            "VAN-2",
            "Bad",
            "ccs",
            40_000,
            41_000,
            100_000,
            250,
            40_000,
        )
    with pytest.raises(NotFoundError):
        efleet_registry.add_ev(
            db,
            ACTOR,
            "EV-9",
            "VAN-99",
            "Ghost",
            "ccs",
            40_000,
            36_000,
            100_000,
            250,
            40_000,
        )
    # Connector compatibility and effective power.
    assert efleet_registry.compatibility(db, "EV-1", "CH-1")["compatible"] is True
    mismatch = efleet_registry.compatibility(db, "EV-1", "CH-2")
    assert mismatch["compatible"] is False
    assert mismatch["effective_power_w"] == 0
    # Blank actor refused on mutation.
    with pytest.raises(ValidationError, match="actor"):
        efleet_registry.set_ev_status(db, " ", "EV-1", "maintenance")


def test_session_guards_and_void(db: Database) -> None:
    efleet_world(db)
    night_session(db)
    session = efleet_charging.get_session(db, "SES-1")
    assert session["tariff_code"] == "NIGHT"
    assert efleet_registry.get_ev(db, "EV-1")["current_soc_bps"] == 7000
    # Connector mismatch, impossible power, reversed meter.
    with pytest.raises(ConflictError, match="does not match"):
        efleet_charging.record_session(
            db,
            ACTOR,
            "SES-2",
            "EV-1",
            "CH-2",
            "2027-06-02T23:00",
            "2027-06-03T00:00",
            0,
            1000,
            2000,
            3000,
        )
    with pytest.raises(ValidationError, match="exceeds the 50000 w"):
        efleet_charging.record_session(
            db,
            ACTOR,
            "SES-2",
            "EV-1",
            "CH-1",
            "2027-06-02T23:00",
            "2027-06-02T23:30",
            0,
            40_000,
            1000,
            9000,
        )
    with pytest.raises(ValidationError, match="must exceed meter start"):
        efleet_charging.record_session(
            db,
            ACTOR,
            "SES-2",
            "EV-1",
            "CH-1",
            "2027-06-02T23:00",
            "2027-06-03T00:00",
            5000,
            5000,
            2000,
            2000,
        )
    # Explicit tariff outside its window is refused.
    with pytest.raises(ValidationError, match="does not cover"):
        efleet_charging.record_session(
            db,
            ACTOR,
            "SES-2",
            "EV-1",
            "CH-1",
            "2027-06-02T23:00",
            "2027-06-03T00:00",
            0,
            1000,
            2000,
            3000,
            tariff_code="DAY",
        )
    efleet_charging.void_session(db, ACTOR, "SES-1")
    report = efleet_charging.charging_report(db, "2027-06-01", "2027-06-30")
    assert report["sessions"] == 0


def test_tariff_overlap_refused(db: Database) -> None:
    efleet_world(db)
    efleet_tariffs.add_tariff(
        db, ACTOR, "LATE", "Late rate", "23:00", "05:00", 10, 150, "2027-01-01"
    )
    with pytest.raises(ConflictError, match="overlaps active tariff NIGHT"):
        efleet_tariffs.set_tariff_status(db, ACTOR, "LATE", "active")


def test_charge_planning_feasibility_and_peak_cap(db: Database) -> None:
    efleet_world(db)
    # 20% -> 80% of 54 kWh usable is 32.4 kWh; at 50 kW, 39 minutes.
    plan = efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-1",
        "EV-1",
        "CH-1",
        "2027-06-02T04:00",
        "2027-06-02T06:00",
        2000,
        8000,
        route_code="RT-1",
    )
    assert plan["needed_wh"] == 32_400
    assert plan["minutes_needed"] == 39
    assert plan["feasible"] == 1
    assert plan["latest_start"] == "2027-06-02T05:21"
    efleet_planning.confirm_plan(db, ACTOR, "PL-1")
    # Same EV overlapping is refused; infeasible plans cannot confirm.
    efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-2",
        "EV-1",
        "CH-1",
        "2027-06-02T05:00",
        "2027-06-02T07:00",
        2000,
        8000,
    )
    with pytest.raises(ConflictError, match="already has confirmed plan"):
        efleet_planning.confirm_plan(db, ACTOR, "PL-2")
    tight = efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-3",
        "EV-1",
        "CH-1",
        "2027-06-03T05:50",
        "2027-06-03T06:00",
        2000,
        8000,
    )
    assert tight["feasible"] == 0
    with pytest.raises(ConflictError, match="infeasible"):
        efleet_planning.confirm_plan(db, ACTOR, "PL-3")
    board = efleet_planning.plan_board(db, "2027-06-02")
    assert board["peak_confirmed_w"] == 50_000
    assert board["ready"] is True
    efleet_planning.complete_plan(db, ACTOR, "PL-1")
    assert efleet_registry.get_ev(db, "EV-1")["current_soc_bps"] == 8000


def test_peak_cap_blocks_second_charger_plan(db: Database) -> None:
    efleet_world(db)
    # CH-1 cap is 60 kW: a 50 kW plan leaves no room for a second
    # 50 kW draw on the same charger in the same window. EV-2 is
    # chademo, so use a second ccs EV on a third van.
    from linenloop import vehicles

    vehicles.add_vehicle(db, ACTOR, "VAN-3", "Van three", 800_000, 400)
    efleet_registry.add_ev(
        db,
        ACTOR,
        "EV-3",
        "VAN-3",
        "Electric van three",
        "ccs",
        60_000,
        54_000,
        200_000,
        270,
        50_000,
    )
    efleet_registry.set_ev_status(db, ACTOR, "EV-3", "active")
    efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-1",
        "EV-1",
        "CH-1",
        "2027-06-02T04:00",
        "2027-06-02T06:00",
        2000,
        8000,
    )
    efleet_planning.confirm_plan(db, ACTOR, "PL-1")
    efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-2",
        "EV-3",
        "CH-1",
        "2027-06-02T04:30",
        "2027-06-02T06:30",
        2000,
        8000,
    )
    with pytest.raises(ConflictError, match="over the 60000 w peak cap"):
        efleet_planning.confirm_plan(db, ACTOR, "PL-2")


def test_battery_degradation(db: Database) -> None:
    efleet_world(db)
    first = efleet_battery.record_check(
        db, ACTOR, "BC-1", "EV-1", "2027-01-01", 0, 60_000, cycles=10
    )
    assert first["soh_bps"] == 10000
    latest = efleet_battery.record_check(
        db, ACTOR, "BC-2", "EV-1", "2027-07-01", 50_000_000, 54_000, cycles=210
    )
    assert latest["soh_bps"] == 9000
    report = efleet_battery.battery_report(db, "EV-1")
    assert report["degradation_bps"] == 1000
    assert report["capacity_lost_wh"] == 6000
    # 1000 bps over 50,000 km is 200 bps per 10,000 km.
    assert report["degradation_bps_per_10000km"] == 200
    assert report["health_band"] == "good"
    with pytest.raises(ConflictError, match="already has battery check"):
        efleet_battery.record_check(db, ACTOR, "BC-3", "EV-1", "2027-07-01", 50_000_000, 54_000)
    flagged = efleet_battery.record_check(
        db, ACTOR, "BC-4", "EV-2", "2027-07-01", 80_000_000, 30_000
    )
    assert flagged["status"] == "flagged"
    fleet = efleet_battery.fleet_battery_report(db)
    assert fleet["replace"] == 1
    assert fleet["flagged"] is True


def test_route_carbon_compare_and_select(db: Database) -> None:
    efleet_world(db)
    # Baseline: 120 km on EV-1 at day tariff. Alternative: 100 km
    # charged at night. Energy 32.4 vs 27 kWh.
    efleet_carbon.add_route_plan(
        db,
        ACTOR,
        "RP-BASE",
        "GRP-1",
        "EV-1",
        "DAY",
        120_000,
        route_code="RT-1",
        stops=20,
        baseline=True,
    )
    efleet_carbon.add_route_plan(db, ACTOR, "RP-ALT", "GRP-1", "EV-1", "NIGHT", 100_000, stops=18)
    comparison = efleet_carbon.compare_plans(db, "GRP-1")
    assert comparison["best_code"] == "RP-ALT"
    # Baseline carbon 32400*450/1000 = 14580 g; alt 27000*200/1000
    # = 5400 g; saving 9180 g.
    assert comparison["carbon_saving_g"] == 9180
    assert comparison["saving"] is True
    efleet_carbon.select_route_plan(db, ACTOR, "RP-ALT")
    assert efleet_carbon.get_route_plan(db, "RP-BASE")["status"] == "rejected"
    report = efleet_carbon.carbon_report(db)
    assert report["selected_plans"] == 1
    assert report["carbon_g"] == 5400
    assert report["carbon_saving_g"] == 9180


def test_driver_wellbeing(db: Database) -> None:
    efleet_world(db)
    ok = efleet_wellbeing.record_assignment(
        db,
        ACTOR,
        "AS-1",
        "DRV-1",
        "2027-06-02T06:00",
        "2027-06-02T14:00",
        route_code="RT-1",
        ev_code="EV-1",
        break_minutes=45,
        driving_minutes=300,
    )
    assert ok["night_minutes"] == 0
    assert ok["compliant"] == 1
    bad = efleet_wellbeing.record_assignment(
        db,
        ACTOR,
        "AS-2",
        "DRV-1",
        "2027-06-03T20:00",
        "2027-06-04T08:00",
        break_minutes=0,
        driving_minutes=400,
    )
    # 12 h shift, 8 h night (22:00-06:00), no break: all three.
    assert bad["night_minutes"] == 480
    assert bad["violations"] == "long_shift,break,night"
    report = efleet_wellbeing.wellbeing_report(db, "DRV-1", "2027-06-01", "2027-06-30")
    assert report["assignments"] == 2
    assert report["night_shifts"] == 1
    assert report["violations"] == 1
    assert report["compliant"] is False
    fleet = efleet_wellbeing.fleet_wellbeing(db, "2027-06-01", "2027-06-30")
    assert fleet["drivers"] == 1
    assert fleet["violations"] == 1
