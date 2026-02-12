"""Charge runs, season passes, peak plans, overview and health."""

from __future__ import annotations

import pytest

from conftest import ACTOR, table_names
from leisure_seed import SECOND, charge_run, full_world, leisure_world
from linenloop import leisure_charges, leisure_overview, leisure_passes, leisure_peak
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.export_spec_leisure import TABLES
from linenloop.health_leisure import leisure_checks


def test_charge_run_largest_remainder(db: Database) -> None:
    full_world(db)
    charge_run(db)
    run = leisure_charges.get_charge_run(db, "CHG-1")
    assert run["driver_total"] == 1400
    assert run["allocated_cents"] == 14001
    lines = {(line["subject_kind"], line["subject_code"]): line for line in run["lines"]}
    # 14001 split 1000:400 -- floors 10000/4000, the leftover cent
    # follows the larger remainder to the stadium; shares likewise.
    assert lines[("venue", "STAD-1")]["allocated_cents"] == 10001
    assert lines[("venue", "STAD-1")]["share_bps"] == 7143
    assert lines[("gym_site", "GYM-1")]["allocated_cents"] == 4000
    assert lines[("gym_site", "GYM-1")]["share_bps"] == 2857
    assert sum(line["allocated_cents"] for line in run["lines"]) == 14001
    assert sum(line["share_bps"] for line in run["lines"]) == 10000
    with pytest.raises(ConflictError, match="needs a second person"):
        leisure_charges.finalise_charge_run(db, ACTOR, "CHG-1", "2027-04-01")
    finalised = leisure_charges.finalise_charge_run(db, SECOND, "CHG-1", "2027-04-01")
    assert finalised["status"] == "finalised"
    assert finalised["finalised_by"] == SECOND
    with pytest.raises(StateError, match="only a draft finalises"):
        leisure_charges.finalise_charge_run(db, SECOND, "CHG-1", "2027-04-02")


def test_charge_run_other_drivers_and_empty_period(db: Database) -> None:
    full_world(db)
    attendance = leisure_charges.add_charge_run(
        db, ACTOR, "CHG-ATT", "2027-03-01", "2027-03-31", "attendance", 28000
    )
    assert attendance["driver_total"] == 28000
    assert attendance["lines"][0]["subject_code"] == "STAD-1"
    assert attendance["lines"][0]["allocated_cents"] == 28000
    spa = leisure_charges.add_charge_run(
        db, ACTOR, "CHG-SPA", "2027-03-01", "2027-03-31", "spa_sessions", 1000
    )
    assert spa["lines"][0]["subject_code"] == "SPA-1"
    assert spa["driver_total"] == 10
    with pytest.raises(ConflictError, match="no towel_issued activity"):
        leisure_charges.add_charge_run(
            db, ACTOR, "CHG-X", "2027-05-01", "2027-05-31", "towel_issued", 1000
        )
    with pytest.raises(ValidationError, match="driver kind must be one of"):
        leisure_charges.add_charge_run(
            db, ACTOR, "CHG-Y", "2027-03-01", "2027-03-31", "vibes", 1000
        )


def test_season_pass_redemption_chain(db: Database) -> None:
    full_world(db)
    season_pass = leisure_passes.get_pass(db, "PASS-1")
    assert season_pass["remaining_fixtures"] == 2
    assert season_pass["price_per_fixture_cents"] == 10000
    redeemed = leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-1", "2027-03-06")
    assert redeemed["used_count"] == 1
    assert redeemed["used_bps"] == 5000
    assert redeemed["admissions"][0]["fixture_code"] == "FIX-1"
    with pytest.raises(ConflictError, match="already admitted"):
        leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-1", "2027-03-06")
    leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-2", "2027-03-13")
    assert leisure_passes.get_pass(db, "PASS-1")["remaining_fixtures"] == 0
    with pytest.raises(ConflictError, match="already holds pass PASS-1"):
        leisure_passes.add_pass(
            db,
            ACTOR,
            "PASS-2",
            "STAD-1",
            "HOLDER-001",
            "2027-spring",
            "2027-03-01",
            "2027-05-31",
            2,
        )


def test_season_pass_refusals(db: Database) -> None:
    full_world(db)
    leisure_passes.set_pass_status(db, ACTOR, "PASS-1", "suspended")
    with pytest.raises(StateError, match="admits nobody"):
        leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-1", "2027-03-06")
    leisure_passes.set_pass_status(db, ACTOR, "PASS-1", "active")
    from linenloop import leisure_fixtures

    leisure_fixtures.add_fixture(
        db,
        ACTOR,
        "FIX-JUN",
        "STAD-1",
        "June friendly",
        "2027-06-05T15:00",
        "2027-06-05T17:00",
        expected_attendance=1000,
    )
    with pytest.raises(ValidationError, match="outside pass PASS-1 season"):
        leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-JUN", "2027-06-05")
    leisure_fixtures.set_fixture_status(db, ACTOR, "FIX-2", "cancelled")
    with pytest.raises(StateError, match="cancelled; it admits nobody"):
        leisure_passes.redeem_pass(db, ACTOR, "PASS-1", "FIX-2", "2027-03-13")


def test_peak_plan_arithmetic_and_approval(db: Database) -> None:
    full_world(db)
    plan = leisure_peak.get_peak_plan(db, "PEAK-1")
    assert plan["required_stock"] == 1650
    assert plan["shortfall"] == 0
    assert plan["coverage_bps"] == 10303
    assert plan["peak_day_towels"] == 1600
    assert plan["ready"] is True
    with pytest.raises(ConflictError, match="needs a second person"):
        leisure_peak.approve_peak_plan(db, ACTOR, "PEAK-1", "2027-02-20")
    approved = leisure_peak.approve_peak_plan(db, SECOND, "PEAK-1", "2027-02-20")
    assert approved["status"] == "approved"
    with pytest.raises(StateError, match="its days are frozen"):
        leisure_peak.add_peak_day(db, ACTOR, "PEAK-1", "2027-03-13", 12000, 1000)


def test_peak_plan_shortfall_refuses_approval(db: Database) -> None:
    leisure_world(db)
    short = leisure_peak.add_peak_plan(
        db,
        ACTOR,
        "PEAK-S",
        "STAD-1",
        "Short plan",
        "2027-03-01",
        "2027-03-31",
        1000,
        1600,
        peak_multiplier_bps=15000,
        buffer_bps=1000,
    )
    assert short["required_stock"] == 1650
    assert short["shortfall"] == 50
    assert short["ready"] is False
    with pytest.raises(ConflictError, match="50 towels short"):
        leisure_peak.approve_peak_plan(db, SECOND, "PEAK-S", "2027-02-20")
    with pytest.raises(ValidationError, match="below baseline"):
        leisure_peak.add_peak_plan(
            db,
            ACTOR,
            "PEAK-X",
            "STAD-1",
            "Trough",
            "2027-03-01",
            "2027-03-31",
            1000,
            1000,
            peak_multiplier_bps=9000,
        )
    with pytest.raises(ValidationError, match="outside plan PEAK-S period"):
        leisure_peak.add_peak_day(db, ACTOR, "PEAK-S", "2027-04-01", 1000, 1000)


def test_overview_readiness(db: Database) -> None:
    full_world(db)
    overview = leisure_overview.leisure_overview(db, "2027-03-06")
    assert overview["active_venues"] == 2
    assert overview["fixtures_next_7_days"] == 2
    assert overview["fixture_demand_towels_next_7_days"] == 7000
    assert overview["active_members"] == 3
    assert overview["member_utilisation_bps"] == 300
    # The stadium count breached its limit within 30 days.
    assert overview["loss_breaches_last_30_days"] == 1
    assert overview["towels_lost_last_30_days"] == 60
    assert overview["ready"] is False
    later = leisure_overview.leisure_overview(db, "2027-04-10")
    assert later["loss_breaches_last_30_days"] == 0
    # JOB-1 was due 2027-03-07 and never delivered: still overdue.
    assert later["overdue_turnaround_jobs"] == 1
    assert later["ready"] is False


def test_health_and_export_spec(db: Database) -> None:
    full_world(db)
    charge_run(db)
    checks = leisure_checks(db, table_names(db))
    failures = [check for check in checks if check["status"] == "fail"]
    assert failures == []
    assert {check["name"] for check in checks} >= {
        "leisure_count_reconcile",
        "leisure_charge_split",
        "leisure_peak_arithmetic",
    }
    # Every leisure table travels in the export spec, parents first.
    actual = {
        str(row["name"])
        for row in db.query(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name LIKE 'leisure_%'"
        )
    }
    assert set(TABLES) == actual
    assert list(TABLES).index("leisure_venues") < list(TABLES).index("leisure_fixtures")
    assert list(TABLES).index("leisure_charge_runs") < list(TABLES).index("leisure_charge_lines")
