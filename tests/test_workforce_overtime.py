"""Overtime optimisation: cheapest compliant cover, exact cents."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import leave, overtime_reports, training
from linenloop import overtime_optimisation as overtime
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from workforce_seed import assess, make_plant, make_skill, make_staff, roster_shift

START, END = "2027-03-01", "2027-03-07"  # one week: contract 2400, ceiling 2880


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    make_staff(db, "WSH-A", hourly_rate_cents=1200)
    make_staff(db, "WSH-B", hourly_rate_cents=2000)
    make_staff(db, "WSH-C", hourly_rate_cents=3000)


def _plan(db: Database, demand: int, code: str = "OT-1", **kwargs: object) -> None:
    overtime.create_plan(
        db, ACTOR, code, "washer_operator", START, END, demand, plant_code="NORTH", **kwargs
    )  # type: ignore[arg-type]


def test_cheapest_cover_crosses_tiers(db: Database, seeded: None) -> None:
    # A's overtime (1200 x 1.5 = 1800/h) beats B's straight time
    # (2000/h), so the optimum buys all of A before touching B.
    _plan(db, 3000)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    assert result["status"] == "optimised" and result["unfilled_minutes"] == 0
    allocations = {r["staff_code"]: r for r in result["allocations"]}
    assert set(allocations) == {"WSH-A", "WSH-B"}
    a, b = allocations["WSH-A"], allocations["WSH-B"]
    assert (a["minutes"], a["overtime_minutes"]) == (2880, 480)
    assert (a["base_cents"], a["premium_cents"], a["total_cents"]) == (57600, 4800, 62400)
    assert (b["minutes"], b["overtime_minutes"], b["total_cents"]) == (120, 0, 4000)
    assert result["total_cost_cents"] == 66400 and result["premium_cost_cents"] == 4800


def test_demand_gap_against_roster(db: Database, seeded: None) -> None:
    roster_shift(db, "R-1", "WSH-A", "2027-03-01T06:00", "2027-03-01T14:00")
    _plan(db, 1000)
    gap = overtime.demand_gap(db, "OT-1")
    assert gap["rostered_minutes"] == 450 and gap["shortfall_minutes"] == 550
    assert gap["coverage_bps"] == 4500 and gap["surplus_minutes"] == 0
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    # A still has 1950 straight minutes, cheapest, so A takes all 550.
    assert [(r["staff_code"], r["minutes"]) for r in result["allocations"]] == [("WSH-A", 550)]


def test_surplus_roster_needs_no_cover(db: Database, seeded: None) -> None:
    roster_shift(db, "R-1", "WSH-A", "2027-03-01T06:00", "2027-03-01T14:00")
    _plan(db, 400)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    assert result["allocations"] == [] and result["unfilled_minutes"] == 0
    assert result["total_cost_cents"] == 0


def test_unfilled_when_capacity_runs_out(db: Database, seeded: None) -> None:
    _plan(db, 20000)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    # Three people x 2880 ceiling = 8640 covered, rest named unfilled.
    assert result["unfilled_minutes"] == 20000 - 8640
    assert sum(r["minutes"] for r in result["allocations"]) == 8640


def test_max_overtime_cap_spreads_cover(db: Database, seeded: None) -> None:
    _plan(db, 3000, max_overtime_minutes=60)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    allocations = {r["staff_code"]: r for r in result["allocations"]}
    assert allocations["WSH-A"]["overtime_minutes"] == 60
    assert allocations["WSH-A"]["minutes"] == 2460
    assert allocations["WSH-B"]["minutes"] == 540


def test_leave_training_skill_exclusions_named(db: Database, seeded: None) -> None:
    record = leave.request_leave(db, ACTOR, "WSH-A", "annual", "2027-03-03", "2027-03-03")
    leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    training.add_course(db, ACTOR, "SAFE", "Safety", required_roles="washer_operator")
    training.record_training(db, ACTOR, "WSH-B", "SAFE", "2027-01-04")
    training.record_training(db, ACTOR, "WSH-C", "SAFE", "2027-01-04")
    _plan(db, 600)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    excluded = {r["staff_code"]: r["reason"] for r in result["excluded"]}
    assert "approved annual leave" in excluded["WSH-A"]
    assert [(r["staff_code"], r["minutes"]) for r in result["allocations"]] == [("WSH-B", 600)]


def test_skill_gated_plan(db: Database, seeded: None) -> None:
    make_skill(db)
    assess(db, "WSH-C", 5)
    _plan(db, 600, skill_code="WASH", min_level=3)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    assert [(r["staff_code"], r["minutes"]) for r in result["allocations"]] == [("WSH-C", 600)]
    assert {r["staff_code"] for r in result["excluded"]} == {"WSH-A", "WSH-B"}


def test_plant_scope(db: Database, seeded: None) -> None:
    make_plant(db, "SOUTH")
    make_staff(db, "WSH-S", plant_code="SOUTH", hourly_rate_cents=100)
    _plan(db, 600)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    assert result["allocations"][0]["staff_code"] == "WSH-A"  # cheap SOUTH hand excluded


def test_plan_lifecycle(db: Database, seeded: None) -> None:
    _plan(db, 600)
    with pytest.raises(StateError, match="cannot move"):
        overtime.set_plan_status(db, ACTOR, "OT-1", "approved")
    overtime.optimise_plan(db, ACTOR, "OT-1")
    assert overtime.set_plan_status(db, ACTOR, "OT-1", "draft")["status"] == "draft"
    assert overtime.list_allocations(db, "OT-1") == []
    overtime.optimise_plan(db, ACTOR, "OT-1")
    assert overtime.set_plan_status(db, ACTOR, "OT-1", "approved")["status"] == "approved"
    with pytest.raises(StateError, match="cannot be optimised"):
        overtime.optimise_plan(db, ACTOR, "OT-1")
    with pytest.raises(ValidationError, match="optimise command"):
        overtime.set_plan_status(db, ACTOR, "OT-1", "optimised")


def test_reoptimise_replaces_allocations(db: Database, seeded: None) -> None:
    _plan(db, 600)
    overtime.optimise_plan(db, ACTOR, "OT-1")
    roster_shift(db, "R-1", "WSH-A", "2027-03-01T06:00", "2027-03-01T14:00")
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    assert result["rostered_minutes"] == 450 and result["shortfall_minutes"] == 150
    assert [(r["staff_code"], r["minutes"]) for r in result["allocations"]] == [("WSH-A", 150)]


def test_plan_summary_and_overview(db: Database, seeded: None) -> None:
    _plan(db, 3000)
    overtime.optimise_plan(db, ACTOR, "OT-1")
    summary = overtime_reports.plan_summary(db, "OT-1")
    assert summary["covered_minutes"] == 3000 and summary["people"] == 2
    assert summary["overtime_minutes"] == 480 and summary["spread_minutes"] == 2760
    assert summary["premium_share_bps"] == 723  # 4800 / 66400
    overview = overtime_reports.overtime_overview(db, START, END)
    assert overview["plans"] == 1 and overview["premium_cost_cents"] == 4800
    assert overtime_reports.overtime_overview(db, "2027-04-01", "2027-04-30")["plans"] == 0


@pytest.mark.parametrize(
    "kwargs,match",
    [
        ({"demand": 0}, "demand minutes"),
        ({"premium_bps": 10001}, "premium"),
        ({"role": "wizard"}, "role"),
    ],
)
def test_plan_validation(db: Database, seeded: None, kwargs: dict, match: str) -> None:
    demand = kwargs.pop("demand", 600)
    role = kwargs.pop("role", "washer_operator")
    with pytest.raises(ValidationError, match=match):
        overtime.create_plan(db, ACTOR, "OT-1", role, START, END, demand, **kwargs)


def test_premium_rate_changes_optimum(db: Database, seeded: None) -> None:
    # At double time A's overtime is 2400/h, dearer than B straight
    # 2000/h, so B is bought before A's premium tier.
    _plan(db, 3000, premium_bps=10000)
    result = overtime.optimise_plan(db, ACTOR, "OT-1")
    allocations = {r["staff_code"]: r for r in result["allocations"]}
    assert allocations["WSH-A"]["minutes"] == 2400
    assert allocations["WSH-B"]["minutes"] == 600
    assert result["premium_cost_cents"] == 0


def test_scenario_preview_rates(db: Database, seeded: None) -> None:
    _plan(db, 3000)
    rows = overtime_reports.scenario_preview(db, "OT-1", [0, 10000])
    by_rate = {row["premium_bps"]: row for row in rows}
    assert set(by_rate) == {0, 5000, 10000}
    assert by_rate[5000]["is_plan_rate"] == 1
    assert by_rate[5000]["total_cost_cents"] == 66400
    # Flat rate: A straight+overtime all at 1200, then B straight.
    assert by_rate[0]["premium_cost_cents"] == 0
    assert by_rate[0]["total_cost_cents"] == 2880 * 1200 // 60 + 120 * 2000 // 60
    assert by_rate[10000]["total_cost_cents"] > by_rate[5000]["total_cost_cents"]
