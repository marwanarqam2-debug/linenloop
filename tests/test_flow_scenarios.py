"""What-if scenarios, overview readiness and demand-profile guards."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from flow_seed import NETWORK, PROFILE, SECOND, adopted_plan, flow_world
from linenloop import flow_demand, flow_overview, flow_plans, flow_scenarios, flow_toc
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_demand_surge_scenario_projects_full_saturation(db: Database) -> None:
    flow_world(db)
    flow_scenarios.add_scenario(
        db,
        ACTOR,
        "SC-SURGE",
        NETWORK,
        PROFILE,
        "25% surge",
        "demand_surge",
        delta_bps=2500,
    )
    result = flow_scenarios.evaluate_scenario(db, ACTOR, "SC-SURGE", "2027-02-24")
    # 98M * 1.25 = 122.5M, exactly total capacity.
    assert result["projected_allocated_grams"] == 122_500_000
    assert result["projected_unallocated_grams"] == 0
    assert result["projected_peak_utilisation_bps"] == 10000
    assert {row["node_code"] for row in result["lines"]} == {"NORTH", "SOUTH", "EAST"}


def test_node_outage_scenario_cannot_be_adopted_short(db: Database) -> None:
    flow_world(db)
    flow_scenarios.add_scenario(
        db,
        ACTOR,
        "SC-OUT",
        NETWORK,
        PROFILE,
        "SOUTH down",
        "node_outage",
        target_node="SOUTH",
    )
    result = flow_scenarios.evaluate_scenario(db, ACTOR, "SC-OUT", "2027-02-24")
    assert result["projected_unallocated_grams"] == 10_500_000
    with pytest.raises(StateError, match="unallocated"):
        flow_scenarios.decide_scenario(
            db, SECOND, "SC-OUT", "adopt", "2027-02-25", plan_code="PLAN-OUT"
        )
    rejected = flow_scenarios.decide_scenario(db, ACTOR, "SC-OUT", "reject", "2027-02-25")
    assert rejected["status"] == "rejected"


def test_capacity_uplift_adoption_becomes_approved_plan(db: Database) -> None:
    flow_world(db)
    flow_scenarios.add_scenario(
        db,
        ACTOR,
        "SC-UP",
        NETWORK,
        PROFILE,
        "Double EAST",
        "capacity_uplift",
        delta_bps=10000,
        target_node="EAST",
    )
    with pytest.raises(StateError, match="only an evaluated"):
        flow_scenarios.decide_scenario(
            db, SECOND, "SC-UP", "adopt", "2027-02-25", plan_code="PLAN-UP"
        )
    flow_scenarios.evaluate_scenario(db, ACTOR, "SC-UP", "2027-02-24")
    with pytest.raises(ConflictError, match="second person"):
        flow_scenarios.decide_scenario(
            db, ACTOR, "SC-UP", "adopt", "2027-02-25", plan_code="PLAN-UP"
        )
    decided = flow_scenarios.decide_scenario(
        db, SECOND, "SC-UP", "adopt", "2027-02-25", plan_code="PLAN-UP"
    )
    assert decided["status"] == "adopted"
    assert decided["adopted_plan_code"] == "PLAN-UP"
    plan = flow_plans.get_plan(db, "PLAN-UP")
    assert plan["status"] == "approved"
    assert plan["approved_by"] == SECOND
    assert plan["total_allocated_grams"] == 98_000_000
    # EAST doubled: balanced peak falls below the plain plan's 80%.
    assert plan["peak_utilisation_bps"] < 8000


def test_transport_shock_and_scenario_shape_guards(db: Database) -> None:
    flow_world(db)
    flow_scenarios.add_scenario(
        db,
        ACTOR,
        "SC-FUEL",
        NETWORK,
        PROFILE,
        "Fuel doubles",
        "transport_shock",
        delta_bps=10000,
    )
    result = flow_scenarios.evaluate_scenario(db, ACTOR, "SC-FUEL", "2027-02-24")
    assert result["projected_transport_cents"] == 37_800
    with pytest.raises(ConflictError, match="names its target"):
        flow_scenarios.add_scenario(db, ACTOR, "SC-X", NETWORK, PROFILE, "No target", "node_outage")
    with pytest.raises(ConflictError, match="network-wide"):
        flow_scenarios.add_scenario(
            db,
            ACTOR,
            "SC-Y",
            NETWORK,
            PROFILE,
            "Targeted surge",
            "demand_surge",
            delta_bps=100,
            target_node="NORTH",
        )
    with pytest.raises(ConflictError, match="positive delta"):
        flow_scenarios.add_scenario(
            db,
            ACTOR,
            "SC-Z",
            NETWORK,
            PROFILE,
            "Flat uplift",
            "capacity_uplift",
            delta_bps=0,
            target_node="NORTH",
        )


def test_profile_lifecycle_guards(db: Database) -> None:
    flow_world(db)
    flow_demand.add_profile(db, ACTOR, "WK-11", NETWORK, "Week 11", "2027-03-08", "2027-03-14")
    with pytest.raises(StateError, match="positive gram line"):
        flow_demand.set_profile_status(db, ACTOR, "WK-11", "active")
    flow_demand.add_demand_line(db, ACTOR, "WK-11", "NORTH", 1000)
    with pytest.raises(ConflictError, match="already asks"):
        flow_demand.add_demand_line(db, ACTOR, "WK-11", "NORTH", 1000)
    with pytest.raises(ConflictError, match="asking for nothing"):
        flow_demand.add_demand_line(db, ACTOR, "WK-11", "SOUTH", 0, 0)
    flow_demand.set_profile_status(db, ACTOR, "WK-11", "active")
    with pytest.raises(StateError, match="only in draft"):
        flow_demand.add_demand_line(db, ACTOR, "WK-11", "SOUTH", 1000)
    detail = flow_demand.profile_detail(db, PROFILE)
    assert detail["total_demand_grams"] == 98_000_000
    assert detail["period_days"] == 7


def test_overview_readiness(db: Database) -> None:
    flow_world(db)
    adopted_plan(db)
    overview = flow_overview.flow_overview(db, "2027-02-27")
    assert overview["active_networks"] == 1
    assert overview["active_nodes"] == 3
    assert overview["adopted_plans"] == 1
    assert overview["ready"] is True
    flow_toc.add_cycle(
        db,
        ACTOR,
        "TOC-1",
        NETWORK,
        "Relieve SOUTH",
        "SOUTH",
        "OPS",
        "2027-03-01",
        step_days=7,
    )
    later = flow_overview.flow_overview(db, "2027-03-20")
    assert later["open_toc_cycles"] == 1
    assert later["overdue_toc_steps"] >= 1
    assert later["ready"] is False
    report = flow_overview.network_report(db, NETWORK)
    assert report["link_count"] == 6
    assert len(report["nodes"]) == 3
    assert report["adopted_plans"][0]["code"] == "PLAN-1"
