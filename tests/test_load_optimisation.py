"""Bin packing invariants, seeded property tests, persisted plans."""

from __future__ import annotations

import random

import pytest

from conftest import ACTOR, make_machine, make_plant
from linenloop import load_optimisation as opt
from linenloop.db import Database
from linenloop.errors import ConflictError

MACHINES = [
    opt.Machine("W-1", 100000, ("standard", "delicate")),
    opt.Machine("W-2", 60000, ("standard",)),
    opt.Machine("W-3", 80000, ("thermal_disinfect",)),
]


def test_programmes_never_mix_and_unplaced_named() -> None:
    jobs = [
        opt.Job("J-1", "standard", 90000),
        opt.Job("J-2", "delicate", 50000),
        opt.Job("J-3", "standard", 50000),
        opt.Job("J-4", "thermal_disinfect", 90000),
        opt.Job("J-5", "barrier", 10000),
    ]
    plan = opt.plan_loads(jobs, MACHINES)
    for load in plan.loads:
        assert len({job.program for job in load.jobs}) == 1
        assert load.weight_grams <= load.capacity_grams
    reasons = {job.code: reason for job, reason in plan.unplaced}
    assert "heavier" in reasons["J-4"]
    assert "no machine" in reasons["J-5"]
    assert plan.placed_jobs == 3


@pytest.mark.parametrize("seed", range(20))
def test_seeded_packing_invariants(seed: int) -> None:
    rng = random.Random(seed)
    programs = ["standard", "delicate", "thermal_disinfect"]
    jobs = [
        opt.Job(
            f"J-{i}", rng.choice(programs), rng.randrange(1000, 95000, 500), rng.randrange(0, 480)
        )
        for i in range(rng.randrange(1, 40))
    ]
    plan = opt.plan_loads(jobs, MACHINES)
    placed = [job.code for load in plan.loads for job in load.jobs]
    unplaced = [job.code for job, _ in plan.unplaced]
    assert sorted(placed + unplaced) == sorted(job.code for job in jobs)
    assert len(placed) == len(set(placed))
    for load in plan.loads:
        assert load.weight_grams <= load.capacity_grams
        assert all(job.program == load.program for job in load.jobs)
        machine = next(m for m in MACHINES if m.code == load.machine_code)
        assert load.program in machine.programs


def test_persisted_plan(db: Database) -> None:
    make_plant(db)
    make_machine(db, programs="standard,delicate")
    jobs = [opt.Job("LOT-1", "standard", 80000), opt.Job("LOT-2", "standard", 30000)]
    created = opt.create_load_plan(db, ACTOR, "PLAN-1", "NORTH", "2027-01-05T06:00", jobs)
    assert created["loads"]
    assert created["unplaced"] == []
    fetched = opt.get_load_plan(db, "PLAN-1")
    assert fetched["loads"][0]["jobs"]
    with pytest.raises(ConflictError, match="duplicate job"):
        opt.plan_loads([opt.Job("X", "standard", 1), opt.Job("X", "standard", 1)], MACHINES)


def test_load_validation_guards() -> None:
    with pytest.raises(ConflictError, match="weight must be positive"):
        opt.plan_loads([opt.Job("X", "standard", 0)], MACHINES)
    with pytest.raises(ConflictError, match="capacity must be positive"):
        opt.plan_loads([], [opt.Machine("W-9", 0, ("standard",))])
    with pytest.raises(ConflictError, match="runs no programmes"):
        opt.plan_loads([], [opt.Machine("W-9", 1000, ())])
    empty = opt.plan_loads([], MACHINES)
    assert empty.mean_utilisation_percent == 0.0
