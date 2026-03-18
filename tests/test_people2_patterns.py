"""Shift patterns, optimisation search and fair overtime."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import people2_optimisation, people2_overtime, people2_patterns
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError
from people2_seed import SECOND, overtime_round, pattern_world


def test_pattern_metrics_exact(db: Database) -> None:
    pattern_world(db)
    pattern = people2_patterns.get_pattern(db, "PAT-1")
    assert pattern["cycle_days"] == 8
    assert pattern["work_days"] == 6
    assert pattern["rest_days"] == 2
    assert pattern["night_shifts"] == 2
    assert pattern["weekend_work_days"] == 1
    assert pattern["work_minutes"] == 2880
    assert pattern["avg_weekly_minutes"] == 2520
    assert pattern["max_consecutive_work"] == 6
    assert pattern["max_consecutive_nights"] == 2
    assert pattern["min_rest_minutes"] == 960
    assert pattern["fatigue_points"] == 360
    assert pattern["violation_count"] == 0
    earlies = people2_patterns.get_pattern(db, "PAT-2")
    assert earlies["fatigue_points"] == 200
    assert earlies["avg_weekly_minutes"] == 1920


def test_pattern_violations_block_activation(db: Database) -> None:
    # Seven straight nights: run, nights and weekly minutes all break.
    bad = people2_patterns.add_pattern(
        db, ACTOR, "PAT-BAD", "Nights", people2_patterns.parse_slots("N,N,N,N,N,N,N,R")
    )
    assert bad["violation_count"] >= 2
    evaluated = people2_patterns.evaluate_pattern(db, "PAT-BAD")
    assert evaluated["compliant"] is False
    assert any("consecutive nights" in text for text in evaluated["violations"])
    with pytest.raises(ConflictError, match="breaks its rules"):
        people2_patterns.set_pattern_status(db, ACTOR, "PAT-BAD", "active")
    with pytest.raises(ValidationError, match="only rest"):
        people2_patterns.add_pattern(
            db, ACTOR, "PAT-R", "Rest", people2_patterns.parse_slots("R,R")
        )
    with pytest.raises(ValidationError, match="unknown shift"):
        people2_patterns.parse_slots("E,X,R")


def test_quick_return_rest_rule(db: Database) -> None:
    # Late finishing 22:00 then early at 06:00 is eight hours' rest.
    pattern = people2_patterns.add_pattern(
        db, ACTOR, "PAT-Q", "Quick return", people2_patterns.parse_slots("L,E,R,R")
    )
    assert pattern["min_rest_minutes"] == 480
    assert pattern["violation_count"] == 1


def test_optimisation_exact_tiling(db: Database) -> None:
    pattern_world(db)
    run = people2_optimisation.run_optimisation(
        db, ACTOR, "OPT-1", "Cover one of each", 8, 4, demand_early=1, demand_late=1, demand_night=1
    )
    assert run["feasible"] == 1
    assert run["best_pattern_code"] == "PAT-1"
    assert run["method"] == "exact"
    assert run["shortfall_slots"] == 0
    assert run["surplus_slots"] == 0
    assert run["objective_score"] == 385
    best = run["candidates"][0]
    assert best["offset_counts"] == [1, 0, 1, 0, 1, 0, 1, 0]
    assert best["night_variance_milli"] == 0
    assert best["weekend_variance_milli"] == 250
    with pytest.raises(ConflictError, match="second person"):
        people2_optimisation.adopt_run(db, ACTOR, "OPT-1", "2027-02-01")
    adopted = people2_optimisation.adopt_run(db, SECOND, "OPT-1", "2027-02-01")
    assert adopted["status"] == "adopted"


def test_optimisation_infeasible(db: Database) -> None:
    pattern_world(db)
    run = people2_optimisation.run_optimisation(
        db, ACTOR, "OPT-2", "Impossible nights", 8, 2, demand_night=3, pattern_codes="PAT-2"
    )
    assert run["feasible"] == 0
    assert run["shortfall_slots"] == 24
    with pytest.raises(ConflictError, match="no feasible"):
        people2_optimisation.adopt_run(db, SECOND, "OPT-2", "2027-02-01")


def test_optimisation_local_search_path(db: Database) -> None:
    pattern_world(db)
    # Team 40 over an 8-cycle is far beyond exact enumeration.
    run = people2_optimisation.run_optimisation(
        db,
        ACTOR,
        "OPT-3",
        "Big team",
        28,
        40,
        demand_early=8,
        demand_late=8,
        demand_night=8,
        pattern_codes="PAT-1",
    )
    assert run["method"] == "local_search"
    assert run["shortfall_slots"] == 0
    assert sum(run["candidates"][0]["offset_counts"]) == 40


def test_overtime_water_filling_exact(db: Database) -> None:
    overtime_round(db)
    allocated = people2_overtime.allocate_overtime(db, ACTOR, "OT-1")
    assert allocated["status"] == "allocated"
    assert allocated["allocated_minutes"] == 600
    assert allocated["total_cost_cents"] == 12000
    assert allocated["max_total_minutes"] == 600
    assert allocated["min_total_minutes"] == 450
    assert allocated["variance_milli"] == 5000000
    assert allocated["gini_bps"] == 667
    entries = {row["worker_code"]: row for row in allocated["entries"]}
    assert entries["W-1"]["allocated_minutes"] == 450
    assert entries["W-2"]["allocated_minutes"] == 150
    assert entries["W-3"]["allocated_minutes"] == 0
    assert entries["W-4"]["allocated_minutes"] == 0
    fairness = people2_overtime.overtime_fairness(db, "2027-01-01", "2027-01-31")
    assert fairness["total_minutes"] == 600
    assert fairness["max_minutes"] == 450


def test_overtime_caps_and_pool_rules(db: Database) -> None:
    with pytest.raises(ConflictError, match="eligible caps total 100"):
        people2_overtime.add_overtime_round(
            db,
            ACTOR,
            "OT-X",
            "Too big",
            "2027-01-01",
            "2027-01-31",
            600,
            [("W-1", True, 100, 0, 1200)],
        )
    with pytest.raises(ConflictError, match="appears twice"):
        people2_overtime.add_overtime_round(
            db,
            ACTOR,
            "OT-Y",
            "Dup",
            "2027-01-01",
            "2027-01-31",
            60,
            [("W-1", True, 100, 0, 1200), ("W-1", True, 100, 0, 1200)],
        )
    entries = people2_overtime.parse_entries("W-1:600:0:1200;!W-2:600:0:1200")
    assert entries == [("W-1", True, 600, 0, 1200), ("W-2", False, 600, 0, 1200)]
