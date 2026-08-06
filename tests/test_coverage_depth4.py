"""Depth tests: flow listings/guards, allocation edges, planning reports."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from typing import Any

import pytest

import flow_seed as seed
from conftest import ACTOR, make_contract, make_customer, make_item
from flow_seed import NETWORK, PROFILE, SECOND
from linenloop import deliveries, inventory, laundry, machines, plants, sim_runs, sim_scenarios
from linenloop import flow_allocations as allocations
from linenloop import flow_bottlenecks as bottlenecks
from linenloop import flow_dbr as dbr
from linenloop import flow_demand as demand
from linenloop import flow_networks as networks
from linenloop import flow_plans as plans
from linenloop import flow_scenarios as scenarios
from linenloop import flow_throughput as throughput
from linenloop import flow_toc as toc
from linenloop import planning_reports as planning
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, LinenloopError, StateError, ValidationError
from linenloop.flow_balance import LinkTerms, ServingNode, SourceDemand, allocate
from linenloop.flow_common import queue_wait_milli_minutes
from linenloop.machine_calendar import set_machine_shift

_CODES = {StateError: "state", ConflictError: "conflict", ValidationError: "validation"}
Fn = Callable[..., Any]


def _refused(error: type[LinenloopError], match: str, fn: Fn, *a: Any, **k: Any) -> None:
    with pytest.raises(error, match=match) as exc_info:
        fn(*a, **k)
    assert exc_info.value.code == _CODES[error]


_state = partial(_refused, StateError)
_conflict = partial(_refused, ConflictError)
_invalid = partial(_refused, ValidationError)


def _codes(rows: list[Row]) -> list[Any]:
    return [row["code"] for row in rows]


def _period(db: Database, code: str, constraint: str) -> Row:
    add = partial(throughput.add_period, db, ACTOR, code, NETWORK, "2027-03-01", "2027-03-07")
    return add(1_000_000, 300_000, 350_000, 500_000, 2_000_000, constraint_node=constraint)


def _west_network(db: Database) -> None:
    """NET-2 holding one WEST node, for cross-network refusals."""
    networks.add_network(db, ACTOR, "NET-2", "South region", "OPS")
    add_node = partial(networks.add_node, db, ACTOR, "WEST", "NET-2", "West plant", "plant")
    add_node(500_000, 1000, operating_minutes_per_day=600)


def test_flow_listings_filter_exactly(db: Database) -> None:
    seed.flow_world(db)
    seed.balanced_plan(db)
    add_scenario = partial(scenarios.add_scenario, db, ACTOR, "SC-1", NETWORK, PROFILE)
    add_scenario("Surge", "demand_surge", delta_bps=2500)
    toc.add_cycle(db, ACTOR, "TOC-1", NETWORK, "Relieve SOUTH", "SOUTH", "OPS", "2027-03-01")
    dbr.add_policy(db, ACTOR, "DBR-1", NETWORK, "SOUTH", 120, 60, 60)
    _period(db, "TP-1", "SOUTH")
    bottlenecks.analyse_bottleneck(db, ACTOR, "BN-1", NETWORK, PROFILE, "2027-02-24")
    assert _codes(networks.list_networks(db, status="active")) == ["NET-1"]
    nodes = networks.list_nodes(db, network=NETWORK, status="active")
    assert _codes(nodes) == ["EAST", "NORTH", "SOUTH"]
    links = networks.list_links(db, network=NETWORK)
    pairs = [(r["from_code"], r["to_code"]) for r in links]
    assert pairs[:3] == [("EAST", "NORTH"), ("EAST", "SOUTH"), ("NORTH", "EAST")]
    assert pairs[3:] == [("NORTH", "SOUTH"), ("SOUTH", "EAST"), ("SOUTH", "NORTH")]
    assert _codes(demand.list_profiles(db, network=NETWORK, status="active")) == [PROFILE]
    lines = demand.list_demand_lines(db, PROFILE, limit=2)
    assert [(r["node_code"], r["demand_grams"]) for r in lines] == [
        ("EAST", 7_000_000),
        ("NORTH", 56_000_000),
    ]
    assert _codes(plans.list_plans(db, network=NETWORK, status="draft")) == ["PLAN-1"]
    assert _codes(scenarios.list_scenarios(db, network=NETWORK, status="draft")) == ["SC-1"]
    assert _codes(toc.list_cycles(db, network=NETWORK, status="open")) == ["TOC-1"]
    assert _codes(dbr.list_policies(db, network=NETWORK, status="active")) == ["DBR-1"]
    assert _codes(throughput.list_periods(db, network=NETWORK, status="draft")) == ["TP-1"]
    runs = bottlenecks.list_runs(db, network=NETWORK)
    assert [(r["code"], r["constraint_code"]) for r in runs] == [("BN-1", "SOUTH")]
    # Engine edges: constraint-first; zero-demand source skipped.
    nodes = [(1, "A", 100), (2, "B", 100), (3, "C", 0)]
    serving = {i: ServingNode(i, c, cap, 10) for i, c, cap in nodes}
    links = {(1, 2): LinkTerms(900, 1000), (1, 3): LinkTerms(100, 1000)}
    source = [SourceDemand(1, "A", 150, 0, 5000, 100)]
    result = allocate(source, serving, links, "constraint_first")
    assert [(r.serving_code, r.grams) for r in result.rows] == [("A", 100), ("B", 50)]
    assert (result.total_unallocated_grams, result.peak_utilisation_bps) == (0, 10000)
    sources = [SourceDemand(1, "A", 0, 0, 5000, 100), SourceDemand(2, "B", 50, 0, 5000, 100)]
    result = allocate(sources, serving, {(2, 1): LinkTerms(100, 1000)}, "cheapest")
    assert [(r.source_code, r.serving_code, r.grams) for r in result.rows] == [("B", "B", 50)]
    _invalid("queue wait needs a positive capacity", queue_wait_milli_minutes, 100, 0, 1000)
    _invalid("queue wait needs a positive capacity", queue_wait_milli_minutes, 100, 1000, 0)


def test_cross_network_and_retired_guards(db: Database) -> None:
    seed.flow_world(db)
    _west_network(db)
    add_node = partial(networks.add_node, db, ACTOR)
    add_node("OLD", NETWORK, "Old finishing", "finishing", 100_000, 100)
    set_node = partial(networks.set_node_status, db, ACTOR)
    set_node("OLD", "retired")
    plants.add_plant(db, ACTOR, "SHUT", "Shut plant")
    plants.set_plant_status(db, ACTOR, "SHUT", "closed")
    new_node = partial(add_node, "NEW", NETWORK, "New", "plant", 1000, 10, plant_code="SHUT")
    _state("plant SHUT is closed", new_node)
    demand.add_profile(db, ACTOR, "WK-11", NETWORK, "Week 11", "2027-03-08", "2027-03-14")
    add_line = partial(demand.add_demand_line, db, ACTOR, "WK-11")
    _conflict("is not in profile WK-11's network", add_line, "WEST", 1000)
    _state("is retired; demand cannot be asked", add_line, "OLD", 1000)
    add_link = partial(networks.add_link, db, ACTOR, NETWORK)
    _conflict("flow node WEST is not in network", add_link, "NORTH", "WEST", 1000)
    _state("is retired; links cannot touch it", add_link, "NORTH", "OLD", 1000)
    add_cycle = partial(toc.add_cycle, db, ACTOR, "TOC-X", NETWORK, "Cycle")
    _conflict("flow node WEST is not in network", add_cycle, "WEST", "OPS", "2027-03-01")
    _state("is retired; it constrains nothing", add_cycle, "OLD", "OPS", "2027-03-01")
    record = partial(toc.record_constraint, db, ACTOR, NETWORK, "WEST", "2027-03-01", 9000)
    _conflict("flow node WEST is not in network", record)
    add_policy = partial(dbr.add_policy, db, ACTOR, "DBR-X", NETWORK)
    _conflict("flow node WEST is not in network", add_policy, "WEST", 120, 60, 60)
    _conflict("release interval exceeds", add_policy, "SOUTH", 120, 60, 601)
    _conflict("WEST is not in network", _period, db, "TP-X", "WEST")
    add_scenario = partial(scenarios.add_scenario, db, ACTOR, "SC-X", NETWORK, PROFILE)
    uplift = partial(add_scenario, "Uplift", "capacity_uplift", delta_bps=100, target_node="WEST")
    _conflict("WEST is not in network", uplift)
    _conflict("transport shock needs a non-zero delta", add_scenario, "Fuel", "transport_shock")
    outage = partial(add_scenario, "Out", "node_outage", delta_bps=100, target_node="SOUTH")
    _conflict("node outage is total", outage)
    demand.add_profile(db, ACTOR, "WK-2", "NET-2", "Week 2", "2027-03-01", "2027-03-07")
    demand.add_demand_line(db, ACTOR, "WK-2", "WEST", 1000)
    demand.set_profile_status(db, ACTOR, "WK-2", "active")
    generate = partial(plans.generate_plan, db, ACTOR, "PLAN-X", NETWORK)
    _conflict("demand profile WK-2 is not in network", generate, "WK-2", "Cross")
    _state("only an active profile accepts", generate, "WK-11", "Draft")
    cross = partial(scenarios.add_scenario, db, ACTOR, "SC-Y", NETWORK, "WK-2")
    _conflict("WK-2 is not in network", cross, "Cross", "demand_surge", delta_bps=100)
    analyse = partial(bottlenecks.analyse_bottleneck, db, ACTOR, "BN-X", NETWORK)
    _conflict("demand profile WK-2 is not in network", analyse, "WK-2", "2027-02-24")
    set_network = partial(networks.set_network_status, db, ACTOR, "NET-2")
    assert set_network("paused")["status"] == "paused"
    _state("only an active network accepts", networks.require_network, db, "NET-2", active=True)
    set_network("active")
    set_node("WEST", "retired")
    assert set_network("retired")["status"] == "retired"
    _state("flow network NET-2 is retired", networks.require_network, db, "NET-2")


def test_plan_scenario_toc_dbr_guards(db: Database) -> None:
    seed.flow_world(db)
    seed.adopted_plan(db)
    seed.balanced_plan(db, "PLAN-2")
    move_plan = partial(plans.move_plan, db, ACTOR, "PLAN-1", "superseded")
    _state("superseding a plan names its replacement", move_plan)
    _state("is not an adopted plan of this network", move_plan, replacement="PLAN-2")
    demand.add_profile(db, ACTOR, "WK-11", NETWORK, "Week 11", "2027-03-08", "2027-03-14")
    demand.add_demand_line(db, ACTOR, "WK-11", "NORTH", 1_000_000, 1000)
    demand.set_profile_status(db, ACTOR, "WK-11", "active")
    plans.generate_plan(db, ACTOR, "PLAN-3", NETWORK, "WK-11", "Small week")
    plans.approve_plan(db, SECOND, "PLAN-3", "2027-02-25")
    plans.adopt_plan(db, SECOND, "PLAN-3", "2027-02-26")
    superseded = move_plan(replacement="PLAN-3")
    assert (superseded["status"], superseded["superseded_by_code"]) == ("superseded", "PLAN-3")
    add_scenario = partial(scenarios.add_scenario, db, ACTOR, "SC-1", NETWORK, PROFILE)
    add_scenario("Surge", "demand_surge", delta_bps=2500)
    evaluated = scenarios.evaluate_scenario(db, ACTOR, "SC-1", "2027-02-24")
    assert evaluated["projected_allocated_grams"] == 122_500_000
    decide = partial(scenarios.decide_scenario, db, SECOND, "SC-1", "adopt")
    _state("cannot be adopted before it was evaluated", decide, "2027-02-23", plan_code="PLAN-S")
    _conflict("adopting a scenario names the plan", decide, "2027-02-25")
    networks.set_node_status(db, ACTOR, "EAST", "maintenance")  # capacity leaves the network
    _state("no longer allocates in full", decide, "2027-02-25", plan_code="PLAN-S")
    rejected = scenarios.decide_scenario(db, ACTOR, "SC-1", "reject", "2027-02-25")
    assert rejected["status"] == "rejected"
    _state("it is decided", scenarios.evaluate_scenario, db, ACTOR, "SC-1", "2027-02-26")
    _state("it is decided", scenarios.decide_scenario, db, ACTOR, "SC-1", "reject", "2027-02-26")
    toc.add_cycle(db, ACTOR, "TOC-1", NETWORK, "Relieve SOUTH", "SOUTH", "OPS", "2027-03-01")
    complete = partial(toc.complete_step, db, ACTOR, "TOC-1", "identify", "2027-02-28", "early")
    _state("cannot complete before the cycle started", complete)
    abandoned = toc.abandon_cycle(db, ACTOR, "TOC-1", "2027-03-02", "constraint moved")
    assert (abandoned["status"], abandoned["completed_on"]) == ("abandoned", "2027-03-02")
    _state("it cannot be abandoned", toc.abandon_cycle, db, ACTOR, "TOC-1", "2027-03-03", "again")
    dbr.add_policy(db, ACTOR, "DBR-1", NETWORK, "SOUTH", 120, 60, 60)
    dbr.set_policy_status(db, ACTOR, "DBR-1", "retired")
    _state("it governs nothing", dbr.check_buffer, db, "DBR-1", 1000)
    seed.overload_profile(db)
    analyse = partial(bottlenecks.analyse_bottleneck, db, ACTOR, "BN-X", NETWORK, "PEAK-1")
    _conflict("does not balance profile PEAK-1", analyse, "2027-02-27", plan="PLAN-2")
    _west_network(db)
    add_node = partial(networks.add_node, db, ACTOR)
    add_node("EXTRA", NETWORK, "Extra finishing", "finishing", 500_000, 1000)
    add_node("NEW", NETWORK, "New plant", "plant", 1_000_000, 1000, operating_minutes_per_day=600)
    add_link = partial(networks.add_link, db, ACTOR, NETWORK, "NORTH", "NEW", 1000)
    add_link(transport_cents_per_tonne=1000, transit_minutes=30)
    adopted_alloc = partial(allocations.add_allocation, db, ACTOR, "PLAN-1", "NORTH", "SOUTH", 1)
    _state("allocations edit in draft", adopted_alloc)
    plans.generate_plan(db, ACTOR, "PLAN-M", NETWORK, PROFILE, "Manual", strategy="manual")
    alloc = partial(allocations.add_allocation, db, ACTOR, "PLAN-M")
    _conflict("is not in plan PLAN-M's network", alloc, "WEST", "NORTH", 1000)
    _conflict("demand profile asks nothing of node EXTRA", alloc, "EXTRA", "NORTH", 1000)
    _state("it cannot serve", alloc, "NORTH", "EAST", 1000)  # EAST is in maintenance
    networks.set_node_status(db, ACTOR, "EAST", "active")
    _conflict("over-capacities node EAST", alloc, "SOUTH", "EAST", 1000, 35_001)
    _conflict("no flow link SOUTH -> NEW", alloc, "SOUTH", "NEW", 1000)
    _conflict("exceeds link NORTH -> NEW ceiling", alloc, "NORTH", "NEW", 70_001)
    row = alloc("NORTH", "NEW", 70_000)
    assert (row["transport_cents"], row["utilisation_bps"]) == (70, 10)
    assert plans.get_plan(db, "PLAN-M")["total_allocated_grams"] == 70_000


def _deliver(db: Database, code: str, contract: str, quantity: int) -> None:
    deliveries.plan_delivery(db, ACTOR, code, contract, "2027-02-01", allow_off_day=True)
    deliveries.add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", quantity)
    deliveries.pick_delivery(db, ACTOR, code)
    deliveries.dispatch_delivery(db, ACTOR, code)
    deliveries.complete_delivery(db, ACTOR, code)


def _washed(db: Database, code: str, plant: str, pieces: int, on: str) -> None:
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", pieces, plant_code=plant)
    laundry.create_batch(db, ACTOR, code, "standard", 100_000, plant_code=plant)
    laundry.add_batch_line(db, ACTOR, code, "SHT-Q", pieces)
    for _ in range(4):
        laundry.advance_batch(db, ACTOR, code)
    # No domain backdating: move finished_at into the reporting week.
    with db.write():
        sql = "UPDATE wash_batches SET finished_at = ? WHERE code = ?"
        db.execute(sql, (f"{on}T12:00:00+00:00", code))


def test_planning_headroom_statuses_and_trend(db: Database) -> None:
    make_customer(db)
    make_item(db, weight_grams=650)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 10)  # legacy unassigned pool
    make_contract(db, code="C-U")  # before any plant: no serving plant
    for code, capacity in [("NORTH", 6500), ("SOUTH", 6500), ("EAST", 0)]:
        plants.add_plant(db, ACTOR, code, f"{code.title()} plant", daily_capacity_grams=capacity)
    for code, plant in [("C-N", "NORTH"), ("C-S", "SOUTH")]:
        make_contract(db, code=code, plant_code=plant)
    receive = partial(inventory.receive_stock, db, ACTOR, "SHT-Q", 200)
    for plant in ("NORTH", "SOUTH", "EAST"):
        receive(plant_code=plant)
    _deliver(db, "D-N", "C-N", 11)  # 7,150g against 6,500g/day: over
    _deliver(db, "D-S", "C-S", 9)  # 5,850g: exactly 9000 bps, tight
    _deliver(db, "D-U", "C-U", 2)  # no plant on the contract: unassigned
    rows = {r["plant_code"]: r for r in planning.capacity_headroom(db, "2027-02-01", "2027-02-01")}
    assert (rows["NORTH"]["headroom_status"], rows["NORTH"]["utilisation_bps"]) == ("over", 11000)
    assert rows["NORTH"]["headroom_grams_per_day"] == -650
    assert (rows["SOUTH"]["headroom_status"], rows["SOUTH"]["utilisation_bps"]) == ("tight", 9000)
    east_row = rows["EAST"]
    assert (east_row["headroom_status"], east_row["utilisation_bps"]) == ("unknown", None)
    assert (rows["-"]["delivered_grams"], rows["-"]["headroom_status"]) == (1300, "unknown")
    _washed(db, "WB-1", "NORTH", 10, "2027-02-03")
    _washed(db, "WB-2", "NORTH", 10, "2027-02-04")
    _washed(db, "WB-3", "EAST", 5, "2027-02-03")
    trend = {r["plant_code"]: r for r in planning.utilisation_trend(db, "2027-02-01", "2027-02-07")}
    north = trend["NORTH"]
    assert (north["week_start"], north["batches"], north["load_grams"]) == ("2027-02-01", 2, 13_000)
    assert north["weekly_capacity_grams"] == 45_500
    assert (north["utilisation_bps"], north["average_load_grams"]) == (2857, 6500)
    east = trend["EAST"]
    assert (east["weekly_capacity_grams"], east["utilisation_bps"], east["load_grams"]) == (
        0,
        None,
        3250,
    )


def test_planning_scenario_comparison_and_bottlenecks(db: Database) -> None:
    plants.add_plant(db, ACTOR, "NORTH", "North plant", daily_capacity_grams=2_000_000)
    for code in ("W-1", "W-2"):
        machines.add_machine(db, ACTOR, code, "NORTH", f"Washer {code}", "washer", 120_000)
        set_machine_shift(db, ACTOR, code, "mon,tue,wed,thu,fri", "06:00", "14:00")
    create = partial(sim_scenarios.create_scenario, db, ACTOR)
    create("SC-CAP", "Capacity", "capacity", {}, plant_code="NORTH")
    create("SC-MC", "Loss", "montecarlo", {"pieces": 500, "trials": 500}, seed=5)
    weekend = {"days": 2, "jobs_per_day": 10, "start_weekday": 5}
    create("SC-PLANT", "Weekend", "plant", weekend, seed=3, plant_code="NORTH")
    cap_run = sim_runs.run_scenario(db, ACTOR, "SC-CAP", "RUN-CAP")
    sim_runs.run_scenario(db, ACTOR, "SC-MC", "RUN-MC")
    plant_run = sim_runs.run_scenario(db, ACTOR, "SC-PLANT", "RUN-PLANT")
    assert plant_run["summary"]["machines"][0]["utilisation_bps"] is None
    assert planning.bottleneck_ranking(db) == []
    comparison = {r["scenario_code"]: r for r in planning.scenario_comparison(db)}
    cap = comparison["SC-CAP"]
    assert (cap["latest_run"], cap["latest_run_status"]) == ("RUN-CAP", "done")
    base = cap_run["summary"]["base"]
    assert cap["headline"]["unmet_grams_per_day"] == base["unmet_grams_per_day"]
    assert cap["headline"]["utilisation_bps"] == base["utilisation_bps"]
    assert cap["headline"]["recommendation"] == cap_run["summary"]["recommendation"]
    assert comparison["SC-PLANT"]["headline"]["bottleneck_machine"] in ("W-1", "W-2")
