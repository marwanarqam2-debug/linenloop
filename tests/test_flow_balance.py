"""Flow allocation maths and plan lifecycle: exact integers only."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from flow_seed import (
    NETWORK,
    PROFILE,
    SECOND,
    THIRD,
    adopted_plan,
    balanced_plan,
    flow_world,
    overload_profile,
)
from linenloop import flow_allocations, flow_networks, flow_plans
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.flow_balance import LinkTerms, ServingNode, SourceDemand, allocate
from linenloop.flow_common import (
    capacity_over_period,
    largest_remainder,
    queue_wait_milli_minutes,
    transport_cents,
    utilisation_bps,
)


def test_largest_remainder_exact_and_deterministic() -> None:
    assert largest_remainder(35, [70, 35, 17]) == [20, 10, 5]
    # Ties: larger remainder, then larger weight, then earlier slot.
    assert largest_remainder(10, [1, 1, 1]) == [4, 3, 3]
    assert largest_remainder(7, [2, 2, 3]) == [2, 2, 3]
    assert largest_remainder(0, [5, 5]) == [0, 0]
    assert sum(largest_remainder(1_000_003, [7, 11, 13, 17])) == 1_000_003
    with pytest.raises(ValidationError, match="zero weights"):
        largest_remainder(5, [0, 0])
    with pytest.raises(ValidationError, match="non-negative"):
        largest_remainder(-1, [1])


def test_exact_capacity_transport_and_queue_arithmetic() -> None:
    assert capacity_over_period(1_000_000, 600, 7, 10000) == 70_000_000
    assert capacity_over_period(333, 61, 3, 9000) == 333 * 61 * 3 * 9000 // 600_000
    assert transport_cents(20_000_000, 400) == 8_000
    assert transport_cents(1_500, 333) == 0  # 0.4995 cents rounds down, once
    assert transport_cents(1_502, 333) == 1
    assert utilisation_bps(56_000_000, 70_000_000) == 8000
    assert utilisation_bps(10, 0) == 1_000_000
    assert utilisation_bps(0, 0) == 0
    # rho=0.8: factor 4 over a 60,000 milli-minute tonne service.
    assert queue_wait_milli_minutes(56_000_000, 70_000_000, 1_000_000) == 240_000
    # Saturated: backlog clearance plus service, exact.
    assert queue_wait_milli_minutes(42_000_000, 35_000_000, 500_000) == 960_000
    assert queue_wait_milli_minutes(0, 35_000_000, 500_000) == 0


def test_engine_strategies_differ_and_respect_ceilings() -> None:
    serving = {
        1: ServingNode(1, "A", 100, 1000),
        2: ServingNode(2, "B", 100, 1000),
    }
    sources = [SourceDemand(1, "A", 150, 0, 5000, 100)]
    links = {(1, 2): LinkTerms(900, 40)}
    cheapest = allocate(sources, serving, links, "cheapest")
    assert [(r.serving_code, r.grams) for r in cheapest.rows] == [("A", 100), ("B", 40)]
    assert cheapest.total_unallocated_grams == 10
    balanced = allocate(sources, serving, links, "balanced")
    # Proportional split wants 75/75; the link ceiling caps B at 40
    # and the refused 35 redistributes to A up to its capacity.
    assert [(r.serving_code, r.grams) for r in balanced.rows] == [("A", 100), ("B", 40)]
    roomy = allocate(
        [SourceDemand(1, "A", 100, 30, 5000, 100)],
        serving,
        {(1, 2): LinkTerms(900, 1000)},
        "balanced",
    )
    assert [(r.serving_code, r.grams, r.pieces) for r in roomy.rows] == [
        ("A", 50, 15),
        ("B", 50, 15),
    ]
    with pytest.raises(ValidationError, match="strategy"):
        allocate(sources, serving, links, "manual")


def test_balanced_plan_lands_every_node_at_eighty_percent(db: Database) -> None:
    flow_world(db)
    balanced_plan(db)
    plan = flow_plans.plan_detail(db, "PLAN-1")
    assert plan["total_demand_grams"] == 98_000_000
    assert plan["total_allocated_grams"] == 98_000_000
    assert plan["total_unallocated_grams"] == 0
    assert plan["total_transport_cents"] == 18_900
    assert plan["peak_utilisation_bps"] == 8000
    by_pair = {
        (row["source_code"], row["serving_code"]): row["allocated_grams"]
        for row in plan["allocations"]
    }
    assert by_pair[("SOUTH", "NORTH")] == 20_000_000
    assert by_pair[("NORTH", "NORTH")] == 32_000_000
    assert by_pair[("EAST", "EAST")] == 1_000_000
    serving_totals: dict[str, int] = {}
    for row in plan["allocations"]:
        serving_totals[row["serving_code"]] = serving_totals.get(row["serving_code"], 0) + int(
            row["allocated_grams"]
        )
    assert serving_totals == {"NORTH": 56_000_000, "SOUTH": 28_000_000, "EAST": 14_000_000}


def test_cheapest_plan_keeps_volume_home(db: Database) -> None:
    flow_world(db)
    plan = flow_plans.generate_plan(
        db, ACTOR, "PLAN-C", NETWORK, PROFILE, "Cheapest", strategy="cheapest"
    )
    assert plan["total_transport_cents"] == 0
    assert plan["peak_utilisation_bps"] == 10000


def test_plan_lifecycle_second_person_and_supersede(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    assert flow_plans.get_plan(db, "PLAN-1")["status"] == "adopted"
    balanced_plan(db, "PLAN-2")
    with pytest.raises(ConflictError, match="second person"):
        flow_plans.approve_plan(db, ACTOR, "PLAN-2", "2027-02-25")
    flow_plans.approve_plan(db, SECOND, "PLAN-2", "2027-02-25")
    with pytest.raises(StateError, match="before it was approved"):
        flow_plans.adopt_plan(db, SECOND, "PLAN-2", "2027-02-24")
    flow_plans.adopt_plan(db, THIRD, "PLAN-2", "2027-02-27")
    old = flow_plans.get_plan(db, "PLAN-1")
    assert old["status"] == "superseded" and old["superseded_by_code"] == "PLAN-2"
    with pytest.raises(StateError, match="cannot move"):
        flow_plans.approve_plan(db, SECOND, "PLAN-2", "2027-02-28")


def test_unallocated_plan_cannot_be_approved(db: Database) -> None:
    flow_world(db)
    overload_profile(db)
    plan = flow_plans.generate_plan(db, ACTOR, "PLAN-P", NETWORK, "PEAK-1", "Peak")
    assert plan["total_allocated_grams"] == 122_500_000
    assert plan["total_unallocated_grams"] == 17_500_000
    with pytest.raises(StateError, match="unallocated"):
        flow_plans.approve_plan(db, SECOND, "PLAN-P", "2027-02-25")
    rejected = flow_plans.move_plan(db, ACTOR, "PLAN-P", "rejected")
    assert rejected["status"] == "rejected"


def test_manual_allocations_refuse_over_capacity(db: Database) -> None:
    flow_world(db)
    flow_plans.generate_plan(db, ACTOR, "PLAN-M", NETWORK, PROFILE, "Manual", strategy="manual")
    row = flow_allocations.add_allocation(db, ACTOR, "PLAN-M", "SOUTH", "EAST", 17_500_000, 7_000)
    assert row["transport_cents"] == 5_250
    assert row["utilisation_bps"] == 10000
    # EAST is now full: one more gram is a conflict, not a warning.
    with pytest.raises(ConflictError, match="over-capacities"):
        flow_allocations.add_allocation(db, ACTOR, "PLAN-M", "NORTH", "EAST", 1)
    with pytest.raises(ConflictError, match="already allocates"):
        flow_allocations.add_allocation(db, ACTOR, "PLAN-M", "SOUTH", "EAST", 1)
    with pytest.raises(ConflictError, match="remaining demand"):
        flow_allocations.add_allocation(db, ACTOR, "PLAN-M", "EAST", "NORTH", 7_000_001)
    plan = flow_plans.get_plan(db, "PLAN-M")
    assert plan["total_allocated_grams"] == 17_500_000
    assert plan["peak_utilisation_bps"] == 10000


def test_network_node_link_guards(db: Database) -> None:
    flow_world(db)
    with pytest.raises(ConflictError, match="already exists"):
        flow_networks.add_link(db, ACTOR, NETWORK, "NORTH", "SOUTH", 1000)
    with pytest.raises(ConflictError, match="itself"):
        flow_networks.add_link(db, ACTOR, NETWORK, "NORTH", "NORTH", 1000)
    with pytest.raises(ConflictError, match="no such plant"):
        flow_networks.add_node(
            db, ACTOR, "WEST", NETWORK, "West", "plant", 1000, 10, plant_code="NOPE"
        )
    with pytest.raises(ValidationError, match="efficiency"):
        flow_networks.add_node(
            db, ACTOR, "WEST", NETWORK, "West", "plant", 1000, 10, efficiency_bps=0
        )
    adopted_plan(db)
    with pytest.raises(StateError, match="depended on"):
        flow_networks.set_node_status(db, ACTOR, "SOUTH", "retired")
    with pytest.raises(StateError, match="live node"):
        flow_networks.set_network_status(db, ACTOR, NETWORK, "retired")
