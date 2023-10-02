"""Labour standards, time studies and line balancing."""

from __future__ import annotations

import random

import pytest

from conftest import ACTOR, make_plant
from linenloop import labour_operations, line_balance_studies, time_studies, time_study_analysis
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.labour_standards import (
    efficiency_bps,
    flag_outliers,
    labour_cost_cents,
    required_sample_size,
    standard_from_observed,
    summarise_observations,
)
from linenloop.line_balancing import (
    TaskSpec,
    balance,
    positional_weights,
    takt_milli_minutes,
    validate_tasks,
    what_if_demand,
)
from linenloop.production_common import seconds_to_milli_minutes
from linenloop.staff import add_staff


def test_standard_from_observed_exact() -> None:
    result = standard_from_observed(200, rating_bps=11000, allowance_bps=1500)
    assert result["normal_milli_minutes"] == 220
    assert result["allowance_milli_minutes"] == 33
    assert result["standard_milli_minutes"] == 253


def test_summarise_with_iqr_outlier_exact() -> None:
    result = summarise_observations([200, 210, 190, 205, 195, 200, 1000])
    assert result["outlier_indices"] == [6]
    assert result["included_count"] == 6
    assert result["observed_mean_milli_minutes"] == 200
    assert result["median_milli_minutes"] == 200
    assert result["stdev_milli_minutes"] == 7
    assert result["standard_milli_minutes"] == 224


def test_outlier_methods_agree_on_wild_reading() -> None:
    values = [200, 210, 190, 205, 195, 200, 1000]
    assert flag_outliers(values, "sigma") == (6,)
    assert flag_outliers(values, "mad") == (6,)
    assert flag_outliers(values, "none") == ()
    assert flag_outliers([100, 100, 100, 100], "iqr") == ()
    assert flag_outliers([100, 500], "iqr") == ()  # too few to judge


def test_outlier_screen_never_excludes_majority_seeded() -> None:
    rng = random.Random(7)
    for _ in range(50):
        values = [rng.randint(50, 5000) for _ in range(rng.randint(4, 30))]
        for method in ("iqr", "sigma", "mad"):
            assert len(flag_outliers(values, method)) <= len(values) // 2


def test_manual_exclusion_and_rating() -> None:
    result = summarise_observations(
        [200, 210, 190, 900],
        rating_bps=10000,
        allowance_bps=0,
        outlier_method="none",
        manually_excluded=[3],
    )
    assert result["included_count"] == 3
    assert result["observed_mean_milli_minutes"] == 200
    assert result["manual_excluded_indices"] == [3]


def test_required_sample_size_exact() -> None:
    assert required_sample_size(200, 20, confidence=95, precision_bps=500) == 16
    assert required_sample_size(200, 0) == 1
    assert required_sample_size(200, 20, confidence=99) > required_sample_size(
        200, 20, confidence=90
    )
    with pytest.raises(ValidationError, match="confidence"):
        required_sample_size(200, 20, confidence=80)


def test_efficiency_and_cost_exact_cents() -> None:
    assert efficiency_bps(250, units=480, actual_minutes=120) == 10000
    assert efficiency_bps(250, units=240, actual_minutes=120) == 5000
    assert labour_cost_cents(250, hourly_rate_cents=1800, units=480) == 3600
    assert labour_cost_cents(250, hourly_rate_cents=1800) == 8


def test_seconds_to_milli_minutes_exact_decimal() -> None:
    assert seconds_to_milli_minutes("12.5") == 208
    assert seconds_to_milli_minutes("60") == 1000
    assert seconds_to_milli_minutes("0.5") == 8
    with pytest.raises(ValidationError):
        seconds_to_milli_minutes("soon")


def seed_operation(db: Database) -> None:
    make_plant(db)
    labour_operations.add_operation(
        db, ACTOR, "FOLD", "Fold sheets", plant_code="NORTH", unit="piece"
    )


def test_study_lifecycle_publishes_standard(db: Database) -> None:
    seed_operation(db)
    add_staff(db, ACTOR, "WSH-1", "Wren", "finisher", plant_code="NORTH")
    time_studies.create_study(
        db,
        ACTOR,
        "TS-1",
        "FOLD",
        staff_code="WSH-1",
        studied_on="2027-01-04",
        rating_bps=10000,
        allowance_bps=1200,
    )
    time_studies.add_observations(db, ACTOR, "TS-1", [200, 210, 190, 205, 195, 200, 1000])
    summary = time_study_analysis.analyse_study(db, "TS-1")
    assert summary["standard_milli_minutes"] == 224
    assert summary["excluded_count"] == 1
    finalised = time_study_analysis.finalise_study(db, ACTOR, "TS-1")
    assert finalised["status"] == "finalised"
    assert labour_operations.get_operation(db, "FOLD")["standard_milli_minutes"] == 224
    history = time_study_analysis.standard_history(db, "FOLD")
    assert history[-1]["new_milli_minutes"] == 224
    assert history[-1]["study_code"] == "TS-1"
    with pytest.raises(StateError, match="readings are closed"):
        time_studies.add_observation(db, ACTOR, "TS-1", 200)


def test_finalise_refuses_thin_sample_without_force(db: Database) -> None:
    seed_operation(db)
    time_studies.create_study(db, ACTOR, "TS-1", "FOLD")
    time_studies.add_observations(db, ACTOR, "TS-1", [200, 210])
    with pytest.raises(ConflictError, match="fewer than the minimum"):
        time_study_analysis.finalise_study(db, ACTOR, "TS-1")
    forced = time_study_analysis.finalise_study(db, ACTOR, "TS-1", force=True)
    assert forced["status"] == "finalised"


def test_manual_exclusion_needs_reason(db: Database) -> None:
    seed_operation(db)
    time_studies.create_study(db, ACTOR, "TS-1", "FOLD")
    time_studies.add_observations(db, ACTOR, "TS-1", [200, 210, 190, 900])
    with pytest.raises(StateError, match="needs a reason"):
        time_studies.set_observation_excluded(db, ACTOR, "TS-1", 4, True)
    study = time_studies.set_observation_excluded(db, ACTOR, "TS-1", 4, True, "dropped bundle")
    assert study["observations"][3]["excluded"] == 1
    summary = time_study_analysis.analyse_study(db, "TS-1")
    assert summary["manual_excluded_indices"] == [3]


def test_efficiency_report_uses_published_standard(db: Database) -> None:
    seed_operation(db)
    with pytest.raises(StateError, match="no published standard"):
        time_study_analysis.efficiency_report(db, "FOLD", units=10, actual_minutes=60)
    time_studies.create_study(db, ACTOR, "TS-1", "FOLD", allowance_bps=2500)
    time_studies.add_observations(db, ACTOR, "TS-1", [200] * 6)
    time_study_analysis.finalise_study(db, ACTOR, "TS-1")
    report = time_study_analysis.efficiency_report(
        db, "FOLD", units=480, actual_minutes=120, hourly_rate_cents=1800
    )
    assert report["standard_milli_minutes"] == 250
    assert report["efficiency_bps"] == 10000
    assert report["labour_cost_cents"] == 3600


def test_retire_operation_with_draft_study_refused(db: Database) -> None:
    seed_operation(db)
    time_studies.create_study(db, ACTOR, "TS-1", "FOLD")
    with pytest.raises(ConflictError, match="draft study"):
        labour_operations.retire_operation(db, ACTOR, "FOLD")
    time_study_analysis.cancel_study(db, ACTOR, "TS-1")
    assert labour_operations.retire_operation(db, ACTOR, "FOLD")["status"] == "retired"


# --- line balancing -------------------------------------------------------

TASKS = [
    TaskSpec("A", "Shake", 400),
    TaskSpec("B", "Feed", 600, ("A",)),
    TaskSpec("C", "Iron", 800, ("B",)),
    TaskSpec("D", "Fold", 500, ("C",)),
    TaskSpec("E", "Pack", 300, ("D",)),
    TaskSpec("F", "Inspect", 200, ("E",)),
]


def test_takt_and_positional_weights_exact() -> None:
    assert takt_milli_minutes(450, 300) == 1500
    weights = positional_weights(TASKS)
    assert weights == {"A": 2800, "B": 2400, "C": 1800, "D": 1000, "E": 500, "F": 200}


def test_balance_exact_stations_and_efficiency() -> None:
    result = balance(TASKS, 1500)
    assert result["stations_used"] == 3
    assert result["theoretical_stations"] == 2
    assert result["balance_efficiency_bps"] == 6222
    assert result["idle_milli_minutes"] == 1700
    assert result["bottleneck_station"] == 2
    assert result["feasible"] is True
    assert [s["tasks"] for s in result["stations"]] == [
        ["A", "B"],
        ["C", "D"],
        ["E", "F"],
    ]
    assert [s["load_milli_minutes"] for s in result["stations"]] == [1000, 1300, 500]


def test_balance_overloaded_task_flagged() -> None:
    result = balance(TASKS, 500)
    assert result["feasible"] is False
    assert result["overloaded_tasks"] == ["B", "C"]
    overloaded = [s for s in result["stations"] if s["overload_milli_minutes"] > 0]
    assert overloaded


def test_balance_precedence_invariant_seeded() -> None:
    rng = random.Random(4242)
    for _ in range(30):
        count = rng.randint(3, 14)
        tasks = []
        for i in range(count):
            predecessors = tuple(f"T{j}" for j in range(i) if rng.random() < 0.25)
            tasks.append(TaskSpec(f"T{i}", f"Task {i}", rng.randint(100, 900), predecessors))
        result = balance(tasks, rng.choice([800, 1200, 2000]))
        station_of = {a["task_code"]: a["station_number"] for a in result["assignments"]}
        assert sorted(station_of) == sorted(t.code for t in tasks)
        for task in tasks:
            for predecessor in task.predecessors:
                assert station_of[predecessor] <= station_of[task.code]
        for station in result["stations"]:
            if station["load_milli_minutes"] > result["takt_milli_minutes"]:
                assert len(station["tasks"]) == 1


def test_validate_tasks_rejects_cycle_and_unknown() -> None:
    cyclic = [TaskSpec("A", "a", 100, ("B",)), TaskSpec("B", "b", 100, ("A",))]
    with pytest.raises(ValidationError, match="cycle"):
        validate_tasks(cyclic)
    with pytest.raises(ValidationError, match="unknown predecessor"):
        validate_tasks([TaskSpec("A", "a", 100, ("Z",))])


def test_what_if_demand_exact_rows() -> None:
    rows = what_if_demand(TASKS, available_minutes=450, demands=[300, 450, 900])
    assert [r["takt_milli_minutes"] for r in rows] == [1500, 1000, 500]
    assert [r["stations_used"] for r in rows] == [3, 3, 5]
    assert rows[1]["balance_efficiency_bps"] == 9333
    assert rows[2]["feasible"] is False


def seed_line_study(db: Database) -> None:
    make_plant(db)
    line_balance_studies.create_study(
        db, ACTOR, "LB-1", "Finishing line", 450, 300, plant_code="NORTH"
    )
    for task in TASKS:
        line_balance_studies.add_task(
            db,
            ACTOR,
            "LB-1",
            task.code,
            task.name,
            standard_milli_minutes=task.standard_milli_minutes,
            predecessors=task.predecessors,
        )


def test_line_study_balance_persists_assignment(db: Database) -> None:
    seed_line_study(db)
    result = line_balance_studies.balance_study(db, ACTOR, "LB-1")
    assert result["stations_used"] == 3
    study = line_balance_studies.get_study(db, "LB-1")
    assert study["status"] == "balanced"
    assert study["takt_milli_minutes"] == 1500
    assert len(study["assignments"]) == 6
    rows = line_balance_studies.what_if(db, "LB-1", [300, 900])
    assert rows[0]["feasible"] is True
    assert rows[1]["feasible"] is False
    finalised = line_balance_studies.set_study_status(db, ACTOR, "LB-1", "finalised")
    assert finalised["status"] == "finalised"


def test_adding_task_after_balance_resets_to_draft(db: Database) -> None:
    seed_line_study(db)
    line_balance_studies.balance_study(db, ACTOR, "LB-1")
    line_balance_studies.add_task(
        db,
        ACTOR,
        "LB-1",
        "G",
        "Stack",
        standard_milli_minutes=150,
        predecessors=("F",),
    )
    study = line_balance_studies.get_study(db, "LB-1")
    assert study["status"] == "draft"
    assert study["assignments"] == []


def test_task_time_pulled_from_labour_standard(db: Database) -> None:
    seed_line_study(db)
    labour_operations.add_operation(
        db, ACTOR, "FOLD", "Fold", plant_code="NORTH", standard_milli_minutes=500
    )
    line_balance_studies.create_study(db, ACTOR, "LB-2", "Second line", 450, 300)
    line_balance_studies.add_task(db, ACTOR, "LB-2", "D", "Fold", operation_code="FOLD")
    tasks = line_balance_studies.list_tasks(db, "LB-2")
    assert tasks[0]["standard_milli_minutes"] == 500
    assert tasks[0]["operation_code"] == "FOLD"
