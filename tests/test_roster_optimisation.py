"""Roster assignment: scarcity first, overtime last."""

from __future__ import annotations

import random

import pytest

from conftest import ACTOR, make_plant
from linenloop import roster_optimisation as ro
from linenloop import staff
from linenloop.db import Database
from linenloop.errors import ConflictError

STAFF = [
    ro.StaffMember("ANN", "washer", "NORTH", 2400, 1500, frozenset({"CHEM"})),
    ro.StaffMember("BOB", "washer", "NORTH", 2400, 1400),
    ro.StaffMember("CAT", "driver", "SOUTH", 2400, 1600, frozenset({"HGV"})),
]


def test_scarce_shift_filled_first_and_overtime_avoided() -> None:
    shifts = [
        ro.ShiftDemand("S-1", "washer", "NORTH", 2400),
        ro.ShiftDemand("S-2", "washer", "NORTH", 480, required_training="CHEM"),
        ro.ShiftDemand("S-3", "driver", "NORTH", 480, required_training="HGV"),
        ro.ShiftDemand("S-4", "manager", "NORTH", 480),
    ]
    plan = ro.plan_roster(shifts, STAFF)
    by_shift = {a.shift_code: a for a in plan.assignments}
    assert by_shift["S-2"].staff_code == "ANN"
    assert by_shift["S-1"].staff_code == "BOB"
    assert by_shift["S-3"].travel
    assert plan.unfilled[0][0].code == "S-4"
    assert plan.overtime_minutes == 0
    with pytest.raises(ConflictError, match="duplicate"):
        ro.plan_roster([shifts[0], shifts[0]], STAFF)


@pytest.mark.parametrize("seed", range(10))
def test_seeded_roster_caps_respected(seed: int) -> None:
    rng = random.Random(seed)
    shifts = [
        ro.ShiftDemand(
            f"S-{i}", rng.choice(["washer", "driver"]), "NORTH", rng.choice([240, 480, 720])
        )
        for i in range(15)
    ]
    plan = ro.plan_roster(shifts, STAFF)
    assert len(plan.assignments) + len(plan.unfilled) == len(shifts)
    for member in STAFF:
        cap = member.max_minutes or member.contracted_minutes * 3 // 2
        assert plan.minutes_by_staff[member.code] <= cap


def test_staff_pool_and_report(db: Database) -> None:
    make_plant(db)
    staff.add_staff(
        db,
        ACTOR,
        "ANN",
        "Ann",
        "washer_operator",
        plant_code="NORTH",
        weekly_contract_minutes=2400,
        hourly_rate_cents=1500,
    )
    pool = ro.staff_pool(db)
    assert pool[0].code == "ANN"
    report = ro.roster_report(db, [ro.ShiftDemand("S-1", "washer_operator", "NORTH", 480)])
    assert report["assignments"][0]["staff_code"] == "ANN"
    assert report["total_cost_cents"] == 12000
