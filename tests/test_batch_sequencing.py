"""Batch sequencing optimiser and persisted plans."""

from __future__ import annotations

import itertools
import random

import pytest

from conftest import ACTOR, make_machine, make_plant
from linenloop import changeover_rules, sequence_plans
from linenloop.batch_sequencing import (
    SeqJob,
    changeover_minutes,
    default_changeover,
    evaluate,
    nearest_neighbour,
    optimise,
)
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.laundry import create_batch

PROGRAMS = ("standard", "whites_hot", "colours", "delicate", "thermal_disinfect")
SOILS = ("light", "medium", "heavy", "infectious")


def job(code: str, program: str, soil: str, minutes: int, due: int | None = None) -> SeqJob:
    return SeqJob(code, program, soil, minutes, due)


def test_default_changeover_exact_values() -> None:
    assert default_changeover(("standard", "light"), ("standard", "light")) == 0
    assert default_changeover(("whites_hot", "infectious"), ("standard", "light")) == 44
    assert default_changeover(("standard", "light"), ("whites_hot", "heavy")) == 12
    assert default_changeover(("thermal_disinfect", "heavy"), ("delicate", "light")) == 47
    assert default_changeover(("standard", "light"), ("standard", "heavy")) == 4
    assert default_changeover(("standard", "heavy"), ("standard", "light")) == 24


def test_changeover_asymmetry_rinse_down_costs_more() -> None:
    down = default_changeover(("standard", "infectious"), ("standard", "light"))
    up = default_changeover(("standard", "light"), ("standard", "infectious"))
    assert down == 36
    assert up == 6
    assert down > up


def test_matrix_override_beats_default() -> None:
    matrix = {(("standard", "light"), ("whites_hot", "heavy")): 3}
    assert changeover_minutes(matrix, ("standard", "light"), ("whites_hot", "heavy")) == 3
    assert changeover_minutes(matrix, ("standard", "light"), ("colours", "light")) == 8


def test_evaluate_exact_schedule_with_start_state() -> None:
    jobs = [
        job("B1", "standard", "light", 45, due=50),
        job("B2", "whites_hot", "heavy", 60),
    ]
    plain = evaluate(jobs)
    assert plain["makespan_minutes"] == 117
    assert plain["changeover_minutes"] == 12
    assert plain["late_jobs"] == 0
    started = evaluate(jobs, start_state=("whites_hot", "infectious"))
    assert started["lines"][0]["setup_minutes"] == 44
    assert started["tardiness_minutes"] == 39
    assert started["objective_minutes"] == 200


def test_evaluate_release_offset_creates_idle() -> None:
    jobs = [SeqJob("B1", "standard", "light", 30, release_offset_minutes=100)]
    result = evaluate(jobs)
    assert result["idle_minutes"] == 100
    assert result["makespan_minutes"] == 130


def test_optimise_groups_like_with_like_exact() -> None:
    jobs = [
        job("B1", "whites_hot", "infectious", 60),
        job("B2", "standard", "light", 45),
        job("B3", "standard", "light", 45),
        job("B4", "whites_hot", "heavy", 60),
    ]
    result = optimise(jobs)
    assert result["fifo"]["objective_minutes"] == 266
    assert result["objective_minutes"] == 224
    assert result["changeover_minutes"] == 14
    assert result["saving_minutes"] == 42
    assert result["order"] == ["B2", "B3", "B4", "B1"]


def test_optimise_respects_due_dates() -> None:
    jobs = [
        job("B1", "whites_hot", "heavy", 60),
        job("B2", "standard", "light", 30, due=40),
        job("B3", "whites_hot", "heavy", 60),
    ]
    result = optimise(jobs, tardiness_weight=5)
    assert result["order"][0] == "B2"
    assert result["late_jobs"] == 0
    assert result["objective_minutes"] <= result["fifo"]["objective_minutes"]


def test_optimise_matches_brute_force_on_small_sets() -> None:
    rng = random.Random(20261224)
    for _ in range(12):
        jobs = [
            job(
                f"J{i}",
                rng.choice(PROGRAMS),
                rng.choice(SOILS),
                rng.choice([30, 45, 60]),
            )
            for i in range(7)
        ]
        best = min(
            int(evaluate(list(order))["objective_minutes"])
            for order in itertools.permutations(jobs)
        )
        assert optimise(jobs)["objective_minutes"] == best


def test_optimise_never_worse_than_fifo_seeded() -> None:
    rng = random.Random(99)
    for trial in range(40):
        count = rng.randint(2, 18)
        jobs = [
            SeqJob(
                f"J{trial}-{i}",
                rng.choice(PROGRAMS),
                rng.choice(SOILS),
                rng.randint(20, 90),
                due_offset_minutes=rng.choice([None, rng.randint(60, 600)]),
                weight=rng.randint(1, 3),
            )
            for i in range(count)
        ]
        result = optimise(jobs, tardiness_weight=rng.choice([0, 1, 3]))
        assert result["objective_minutes"] <= result["fifo"]["objective_minutes"]
        assert sorted(result["order"]) == sorted(j.code for j in jobs)
        # Feasibility invariant: offsets chain without overlap.
        lines = result["lines"]
        for previous, current in itertools.pairwise(lines):
            assert current["start_offset_minutes"] >= previous["finish_offset_minutes"]


def test_nearest_neighbour_is_deterministic() -> None:
    jobs = [
        job("B1", "standard", "light", 45),
        job("B2", "whites_hot", "infectious", 60),
        job("B3", "standard", "light", 45),
    ]
    order = nearest_neighbour(jobs, first_code="B1")
    assert [j.code for j in order] == ["B1", "B3", "B2"]


def test_validate_jobs_rejects_duplicates_and_bad_values() -> None:
    with pytest.raises(ValidationError, match="repeats"):
        optimise([job("B1", "standard", "light", 45), job("B1", "colours", "light", 40)])
    with pytest.raises(ValidationError, match="soil class"):
        optimise([job("B1", "standard", "filthy", 45)])
    with pytest.raises(ValidationError, match="at least one"):
        optimise([])


def seed_plant_machine(db: Database) -> None:
    make_plant(db)
    make_machine(db, code="W-1", programs="standard,whites_hot")


def test_stored_rules_override_and_matrix_report(db: Database) -> None:
    seed_plant_machine(db)
    changeover_rules.set_changeover_rule(db, ACTOR, "standard", "whites_hot", "light", "heavy", 3)
    changeover_rules.set_changeover_rule(
        db, ACTOR, "standard", "whites_hot", "light", "heavy", 5, plant_code="NORTH"
    )
    assert changeover_rules.stored_matrix(db)[(("standard", "light"), ("whites_hot", "heavy"))] == 3
    plant_matrix = changeover_rules.stored_matrix(db, "NORTH")
    assert plant_matrix[(("standard", "light"), ("whites_hot", "heavy"))] == 5
    rows = changeover_rules.matrix_report(db, "NORTH", from_program="standard")
    cell = next(
        r
        for r in rows
        if r["from_soil"] == "light" and r["to_program"] == "whites_hot" and r["to_soil"] == "heavy"
    )
    assert cell["setup_minutes"] == 5
    assert cell["source"] == "rule"
    assert len(rows) == 4 * 5 * 4


def test_create_and_apply_plan_pins_batches(db: Database) -> None:
    seed_plant_machine(db)
    create_batch(db, ACTOR, "WB-1", "whites_hot", 50000, plant_code="NORTH")
    create_batch(db, ACTOR, "WB-2", "standard", 50000, plant_code="NORTH")
    jobs = [
        job("WB-1", "whites_hot", "infectious", 60),
        job("WB-2", "standard", "light", 45),
    ]
    plan = sequence_plans.create_plan(
        db, ACTOR, "SEQ-1", jobs, plant_code="NORTH", machine_code="W-1"
    )
    assert plan["status"] == "draft"
    assert plan["saving_minutes"] > 0
    assert [line["batch_code"] for line in plan["lines"]] == ["WB-2", "WB-1"]
    applied = sequence_plans.set_plan_status(db, ACTOR, "SEQ-1", "applied")
    assert applied["pinned_batches"] == 2
    batch = db.query_one("SELECT machine FROM wash_batches WHERE code = 'WB-1'")
    assert batch is not None and batch["machine"] == "W-1"
    compare = sequence_plans.compare_plan(db, "SEQ-1")
    assert compare["objective_minutes"] < compare["fifo_objective_minutes"]


def test_plan_from_queue_uses_programme_cycles(db: Database) -> None:
    seed_plant_machine(db)
    create_batch(db, ACTOR, "WB-1", "whites_hot", 50000, plant_code="NORTH")
    create_batch(db, ACTOR, "WB-2", "standard", 50000, plant_code="NORTH")
    create_batch(db, ACTOR, "WB-3", "standard", 50000, plant_code="NORTH")
    plan = sequence_plans.plan_from_queue(db, ACTOR, "SEQ-Q", plant_code="NORTH")
    assert plan["job_count"] == 3
    assert plan["processing_minutes"] == 60 + 45 + 45
    assert plan["objective_minutes"] <= plan["fifo_objective_minutes"]


def test_plan_from_empty_queue_refused(db: Database) -> None:
    make_plant(db)
    with pytest.raises(StateError, match="no queued"):
        sequence_plans.plan_from_queue(db, ACTOR, "SEQ-Q", plant_code="NORTH")


def test_cancelled_plan_cannot_apply(db: Database) -> None:
    seed_plant_machine(db)
    sequence_plans.create_plan(db, ACTOR, "SEQ-1", [job("B1", "standard", "light", 45)])
    sequence_plans.set_plan_status(db, ACTOR, "SEQ-1", "cancelled")
    with pytest.raises(StateError, match="cannot move"):
        sequence_plans.set_plan_status(db, ACTOR, "SEQ-1", "applied")
    assert sequence_plans.list_plans(db, status="cancelled")
