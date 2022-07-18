"""Plant load balancing assignments and report."""

from __future__ import annotations

import random

import pytest

from conftest import make_machine, make_plant
from linenloop import plant_balancing as pb
from linenloop.db import Database
from linenloop.errors import ConflictError

PLANTS = [
    pb.PlantCapacity("NORTH", 100000, ("standard",), 51.5, -0.12, committed_grams=80000),
    pb.PlantCapacity("SOUTH", 100000, ("standard", "delicate"), 51.4, -0.12),
]


def test_overloaded_home_moves_work() -> None:
    jobs = [
        pb.BatchJob("B-1", "standard", 50000, "NORTH"),
        pb.BatchJob("B-2", "delicate", 10000, "NORTH"),
        pb.BatchJob("B-3", "barrier", 10000, "NORTH"),
    ]
    plan = pb.balance_loads(jobs, PLANTS)
    by_batch = {a.batch_code: a for a in plan.assignments}
    assert by_batch["B-1"].plant_code == "SOUTH"
    assert by_batch["B-1"].moved
    assert by_batch["B-2"].plant_code == "SOUTH"
    assert plan.unplaced[0][0].code == "B-3"
    assert plan.overload_grams["NORTH"] == 0
    with pytest.raises(ConflictError, match="at least one plant"):
        pb.balance_loads(jobs, [])


@pytest.mark.parametrize("seed", range(10))
def test_seeded_balancing_places_everything_capable(seed: int) -> None:
    rng = random.Random(seed)
    jobs = [
        pb.BatchJob(
            f"B-{i}",
            rng.choice(["standard", "delicate"]),
            rng.randrange(1000, 60000),
            rng.choice(["NORTH", "SOUTH"]),
        )
        for i in range(20)
    ]
    plan = pb.balance_loads(jobs, PLANTS)
    assert len(plan.assignments) + len(plan.unplaced) == len(jobs)
    for assignment in plan.assignments:
        job = next(j for j in jobs if j.code == assignment.batch_code)
        plant = next(p for p in PLANTS if p.code == assignment.plant_code)
        assert job.program in plant.programs


def test_balance_report(db: Database) -> None:
    make_plant(db, daily_capacity_grams=500000)
    make_machine(db, programs="standard")
    report = pb.balance_report(db)
    assert report["utilisation_percent"]["NORTH"] == 0.0
    assert report["assignments"] == []
    assert pb.plant_capacities(db)[0].programs == ("standard",)
