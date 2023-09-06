"""Experiment registry, deterministic assignment, decision reports."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.experiment_reports import (
    analyse_experiment,
    decide_experiment,
    observation_summary,
    plan_sample_size,
)
from linenloop.experiments import (
    assign_subject,
    assign_subjects,
    create_experiment,
    get_experiment,
    list_assignments,
    list_experiments,
    record_observation,
    set_experiment_status,
    variant_for,
)


def _running(db: Database, code: str = "EXP-1", kind: str = "proportion") -> None:
    create_experiment(db, ACTOR, code, "Faster turnaround", kind, "on_time_rate")
    set_experiment_status(db, ACTOR, code, "running")


def _observe_arms(db: Database, code: str, control: list[float], treatment: list[float]) -> None:
    """Assign subjects until both arms fill, then record their values."""
    needed = {"control": list(control), "treatment": list(treatment)}
    index = 0
    while needed["control"] or needed["treatment"]:
        subject = f"SUBJ-{index:04d}"
        index += 1
        assignment = assign_subject(db, ACTOR, code, subject)
        variant = str(assignment["variant"])
        if needed[variant]:
            record_observation(db, ACTOR, code, subject, needed[variant].pop(), "2027-03-01")


def test_create_and_lifecycle(db: Database) -> None:
    experiment = create_experiment(
        db,
        ACTOR,
        "EXP-1",
        "Faster turnaround",
        "proportion",
        "on_time_rate",
        hypothesis="same-day wash lifts on-time rate",
        allocation_bps=3000,
    )
    assert experiment["status"] == "draft"
    assert experiment["salt"] == "EXP-1"
    with pytest.raises(ConflictError):
        create_experiment(db, ACTOR, "EXP-1", "dup", "proportion", "x")
    with pytest.raises(ValidationError, match="metric kind"):
        create_experiment(db, ACTOR, "EXP-2", "bad", "ratio", "x")
    with pytest.raises(StateError, match="running"):
        assign_subject(db, ACTOR, "EXP-1", "SUBJ-1")
    set_experiment_status(db, ACTOR, "EXP-1", "running")
    assert get_experiment(db, "EXP-1")["started_at"]
    with pytest.raises(StateError, match="decide_experiment"):
        set_experiment_status(db, ACTOR, "EXP-1", "decided")
    assert [row["code"] for row in list_experiments(db, status="running")] == ["EXP-1"]


def test_assignment_is_deterministic_and_balanced(db: Database) -> None:
    _running(db)
    experiment = get_experiment(db, "EXP-1")
    first = variant_for(experiment, "HTL-01")
    assert variant_for(experiment, "HTL-01") == first
    assigned = assign_subject(db, ACTOR, "EXP-1", "HTL-01")
    assert assigned["variant"] == first
    again = assign_subject(db, ACTOR, "EXP-1", "HTL-01")
    assert again["already_assigned"] is True
    assert again["variant"] == first
    subjects = [f"SUBJ-{i:04d}" for i in range(2000)]
    arms = [variant_for(experiment, subject) for subject in subjects]
    share = arms.count("treatment") / len(arms)
    assert 0.46 < share < 0.54  # 50% allocation, hash-uniform
    bulk = assign_subjects(db, ACTOR, "EXP-1", ["A-1", "A-2", "A-3"])
    assert len(bulk) == 3
    assert len(list_assignments(db, "EXP-1")) == 4


def test_allocation_share_is_respected(db: Database) -> None:
    create_experiment(
        db, ACTOR, "EXP-90", "Mostly treatment", "continuous", "minutes", allocation_bps=9000
    )
    experiment = get_experiment(db, "EXP-90")
    arms = [variant_for(experiment, f"S-{i}") for i in range(2000)]
    assert 0.87 < arms.count("treatment") / 2000 < 0.93


def test_observations_derive_variant_and_validate(db: Database) -> None:
    _running(db)
    with pytest.raises(StateError, match="not assigned"):
        record_observation(db, ACTOR, "EXP-1", "GHOST-1", 1)
    assignment = assign_subject(db, ACTOR, "EXP-1", "HTL-01")
    with pytest.raises(ValidationError, match="0 or 1"):
        record_observation(db, ACTOR, "EXP-1", "HTL-01", 0.5)
    observation = record_observation(db, ACTOR, "EXP-1", "HTL-01", 1, "2027-03-01")
    assert observation["variant"] == assignment["variant"]
    summary = observation_summary(db, "EXP-1")
    assert sum(row["observations"] for row in summary) == 1


def test_proportion_analysis_and_decision(db: Database) -> None:
    _running(db)
    # Control 50/100, treatment 65/100: z = 2.146, p = 0.032.
    _observe_arms(db, "EXP-1", [1] * 50 + [0] * 50, [1] * 65 + [0] * 35)
    report = analyse_experiment(db, "EXP-1")
    assert report["significant"] is True
    assert report["p_value"] == pytest.approx(0.0319, abs=0.001)
    assert report["difference"] == pytest.approx(0.15)
    assert report["relative_lift_percent"] == pytest.approx(30.0)
    assert report["effect_size_kind"] == "cohens_h"
    assert "adopting is supported" in report["recommendation"]
    decided = decide_experiment(db, ACTOR, "EXP-1", "adopt", "ship it")
    assert decided["status"] == "decided"
    assert decided["decision"] == "adopt"
    assert decided["report"]["significant"] is True
    with pytest.raises(StateError):
        decide_experiment(db, ACTOR, "EXP-1", "reject")


def test_continuous_analysis_not_significant(db: Database) -> None:
    _running(db, "EXP-C", "continuous")
    _observe_arms(
        db,
        "EXP-C",
        [10, 12, 11, 13, 10, 12, 11, 13],
        [11, 12, 10, 13, 12, 11, 13, 10],
    )
    report = analyse_experiment(db, "EXP-C")
    assert report["significant"] is False
    assert report["effect_size_kind"] == "cohens_d"
    assert "not significant" in report["recommendation"]
    set_experiment_status(db, ACTOR, "EXP-C", "stopped")
    with pytest.raises(StateError, match="running"):
        record_observation(db, ACTOR, "EXP-C", "SUBJ-0000", 5)


def test_analysis_refuses_thin_arms(db: Database) -> None:
    _running(db)
    assign_subject(db, ACTOR, "EXP-1", "ONLY-1")
    record_observation(db, ACTOR, "EXP-1", "ONLY-1", 1)
    with pytest.raises(ValidationError, match="at least 2 observations per arm"):
        analyse_experiment(db, "EXP-1")


def test_plan_sample_size() -> None:
    plan = plan_sample_size("proportion", 0.02, baseline_rate=0.10)
    assert plan["per_arm_n"] == 3841
    assert plan["total_n"] == 7682
    continuous = plan_sample_size("continuous", 5, stdev_value=10)
    assert continuous["per_arm_n"] == 63
    with pytest.raises(ValidationError, match="baseline"):
        plan_sample_size("proportion", 0.02)
    with pytest.raises(ValidationError, match="standard deviation"):
        plan_sample_size("continuous", 5)


def test_salt_changes_assignment_stream(db: Database) -> None:
    create_experiment(db, ACTOR, "EXP-A", "A", "proportion", "rate", salt="salt-a")
    create_experiment(db, ACTOR, "EXP-B", "B", "proportion", "rate", salt="salt-b")
    a = get_experiment(db, "EXP-A")
    b = get_experiment(db, "EXP-B")
    subjects = [f"S-{i}" for i in range(200)]
    differ = sum(variant_for(a, s) != variant_for(b, s) for s in subjects)
    assert differ > 40  # independent streams, not the same split twice
