"""What-if scenarios: project a shock before adopting it.

Four perturbations of an active profile -- capacity uplift, node
outage, demand surge, transport shock -- evaluated by re-running
the allocation engine without touching any plan. Adoption is
second-person and materialises the projection as an approved plan;
a scenario leaving demand unallocated cannot be adopted, for the
same reason a plan cannot be approved short.
"""

from __future__ import annotations

from dataclasses import replace

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_balance import STRATEGIES, AllocationResult, allocate
from linenloop.flow_common import (
    insert_child_row,
    utilisation_bps,
)
from linenloop.flow_demand import require_active_profile
from linenloop.flow_inputs import link_terms, network_inputs, period_capacities
from linenloop.flow_networks import (
    get_node,
    links_in_network,
    optional_network_id,
    require_network,
)
from linenloop.flow_plans import build_plan, get_plan
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    require_second_person,
    stamp,
)

SCENARIO_KINDS = ("capacity_uplift", "node_outage", "demand_surge", "transport_shock")
SCENARIO_STATUSES = ("draft", "evaluated", "adopted", "rejected")
_SCENARIO_SELECT = (
    "SELECT x.*, n.code AS network_code, p.code AS profile_code,"
    " t.code AS target_code FROM flow_scenarios x"
    " JOIN flow_networks n ON n.id = x.network_id"
    " JOIN flow_demand_profiles p ON p.id = x.profile_id"
    " LEFT JOIN flow_nodes t ON t.id = x.target_node_id"
)
_LINE_SELECT = (
    "SELECT l.*, nd.code AS node_code FROM flow_scenario_lines l"
    " JOIN flow_nodes nd ON nd.id = l.node_id"
)


def get_scenario(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SCENARIO_SELECT, code, "flow scenario")


def scenario_detail(db: Database, code: str) -> Row:
    scenario = get_scenario(db, code)
    scenario["lines"] = db.query(
        f"{_LINE_SELECT} WHERE l.scenario_id = ? ORDER BY nd.code", (scenario["id"],)
    )
    return scenario


def list_scenarios(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SCENARIO_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _SCENARIO_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


@mutation
def add_scenario(
    db: Database,
    actor: str,
    code: str,
    network: str,
    profile: str,
    name: str,
    kind: str,
    delta_bps: int = 0,
    target_node: str = "",
) -> Row:
    code = v.require_code(code, "scenario code")
    parent = require_network(db, network, active=True)
    demand = require_active_profile(db, profile)
    if int(demand["network_id"]) != int(parent["id"]):
        raise ConflictError(f"demand profile {profile} is not in network {network}")
    chosen = v.require_choice(kind, SCENARIO_KINDS, "scenario kind")
    v.require_int(delta_bps, "delta basis points", -9999, 100000)
    target_id: int | None = None
    if chosen in ("capacity_uplift", "node_outage"):
        if not target_node.strip():
            raise ConflictError(f"a {chosen} scenario names its target node")
        target = get_node(db, target_node)
        if int(target["network_id"]) != int(parent["id"]):
            raise ConflictError(f"flow node {target_node} is not in network {network}")
        target_id = int(target["id"])
    elif target_node.strip():
        raise ConflictError(f"a {chosen} scenario is network-wide; it names no target node")
    if chosen in ("capacity_uplift", "demand_surge") and delta_bps <= 0:
        raise ConflictError(f"a {chosen} needs a positive delta")
    if chosen == "transport_shock" and delta_bps == 0:
        raise ConflictError("a transport shock needs a non-zero delta")
    if chosen == "node_outage" and delta_bps != 0:
        raise ConflictError("a node outage is total; its delta is zero")
    create_coded(
        db,
        actor,
        "flow_scenarios",
        "flow_scenario",
        "flow scenario",
        {
            "code": code,
            "network_id": parent["id"],
            "profile_id": demand["id"],
            "target_node_id": target_id,
            "name": v.require_text(name, "scenario name"),
            "kind": chosen,
            "delta_bps": delta_bps,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": chosen, "delta_bps": delta_bps},
    )
    return get_scenario(db, code)


def _project(
    db: Database, scenario: Row, strategy: str
) -> tuple[AllocationResult, dict[int, int], Row, Row]:
    """Run the engine under the scenario's perturbation."""
    parent = require_network(db, str(scenario["network_code"]), active=True)
    demand = require_active_profile(db, str(scenario["profile_code"]))
    nodes, by_id, sources, days = network_inputs(db, int(parent["id"]), demand)
    kind = str(scenario["kind"])
    delta = int(scenario["delta_bps"])
    scale: dict[int, int] = {}
    outage: int | None = None
    if kind == "capacity_uplift":
        scale[int(scenario["target_node_id"])] = 10000 + delta
    elif kind == "node_outage":
        outage = int(scenario["target_node_id"])
    serving = period_capacities(nodes, days, capacity_scale_bps=scale, outage_node_id=outage)
    if kind == "demand_surge":
        sources = [
            replace(
                source,
                demand_grams=source.demand_grams * (10000 + delta) // 10000,
                demand_pieces=source.demand_pieces * (10000 + delta) // 10000,
            )
            for source in sources
        ]
    transport_scale = 10000 + delta if kind == "transport_shock" else None
    terms = link_terms(
        links_in_network(db, int(parent["id"])), by_id, days, transport_scale_bps=transport_scale
    )
    result = allocate(sources, serving, terms, strategy)
    capacities = {node_id: node.capacity_grams for node_id, node in serving.items()}
    return result, capacities, parent, demand


@mutation
def evaluate_scenario(
    db: Database, actor: str, code: str, on: str, strategy: str = "balanced"
) -> Row:
    scenario = get_scenario(db, code)
    if scenario["status"] not in ("draft", "evaluated"):
        raise StateError(f"flow scenario {code} is {scenario['status']}; it is decided")
    day = v.parse_date(on, "evaluation date")
    chosen = v.require_choice(strategy, STRATEGIES[:-1], "strategy")
    result, capacities, _parent, _demand = _project(db, scenario, chosen)
    db.execute("DELETE FROM flow_scenario_lines WHERE scenario_id = ?", (scenario["id"],))
    node_codes = {
        int(row["id"]): str(row["code"])
        for row in db.query(
            "SELECT id, code FROM flow_nodes WHERE network_id = ?", (scenario["network_id"],)
        )
    }
    for node_id in sorted(capacities, key=lambda nid: node_codes.get(nid, "")):
        allocated = result.serving_totals.get(node_id, 0)
        insert_child_row(
            db,
            "flow_scenario_lines",
            {
                "scenario_id": scenario["id"],
                "node_id": node_id,
                "capacity_grams": capacities[node_id],
                "allocated_grams": allocated,
                "utilisation_bps": utilisation_bps(allocated, capacities[node_id]),
                "transport_cents": result.serving_transport.get(node_id, 0),
            },
        )
    db.execute(
        "UPDATE flow_scenarios SET status = 'evaluated',"
        " projected_allocated_grams = ?, projected_unallocated_grams = ?,"
        " projected_transport_cents = ?, projected_peak_utilisation_bps = ?,"
        " evaluated_on = ? WHERE id = ?",
        (
            result.total_allocated_grams,
            result.total_unallocated_grams,
            result.total_transport_cents,
            result.peak_utilisation_bps,
            day.isoformat(),
            scenario["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "flow_scenario.evaluate",
        "flow_scenario",
        int(scenario["id"]),
        {"code": code, "strategy": chosen, "unallocated": result.total_unallocated_grams},
    )
    return scenario_detail(db, code)


@mutation
def decide_scenario(
    db: Database,
    actor: str,
    code: str,
    decision: str,
    on: str,
    plan_code: str = "",
    strategy: str = "balanced",
) -> Row:
    """Adopt an evaluated scenario as an approved plan, or reject it."""
    scenario = get_scenario(db, code)
    chosen = v.require_choice(decision, ("adopt", "reject"), "scenario decision")
    day = v.parse_date(on, "decision date")
    if chosen == "reject":
        if scenario["status"] not in ("draft", "evaluated"):
            raise StateError(f"flow scenario {code} is {scenario['status']}; it is decided")
        db.execute(
            "UPDATE flow_scenarios SET status = 'rejected', decided_by = ?,"
            " decided_on = ? WHERE id = ?",
            (actor, day.isoformat(), scenario["id"]),
        )
        audit_row(
            db, actor, "flow_scenario.reject", "flow_scenario", int(scenario["id"]), {"code": code}
        )
        return get_scenario(db, code)
    require_second_person(actor, str(scenario["created_by"]), f"adopting scenario {code}")
    if scenario["status"] != "evaluated":
        raise StateError(
            f"flow scenario {code} is {scenario['status']}; only an evaluated scenario adopts"
        )
    if day.isoformat() < str(scenario["evaluated_on"]):
        raise StateError(f"scenario {code} cannot be adopted before it was evaluated")
    if int(scenario["projected_unallocated_grams"]) > 0:
        raise StateError(
            f"flow scenario {code} leaves"
            f" {scenario['projected_unallocated_grams']}g unallocated; it cannot be adopted"
        )
    if not plan_code.strip():
        raise ConflictError("adopting a scenario names the plan it becomes")
    chosen_strategy = v.require_choice(strategy, STRATEGIES[:-1], "strategy")
    result, capacities, parent, demand = _project(db, scenario, chosen_strategy)
    if result.total_unallocated_grams > 0:
        raise StateError(f"flow scenario {code} no longer allocates in full; re-evaluate it")
    plan = build_plan(
        db,
        actor,
        v.require_code(plan_code, "plan code"),
        parent,
        demand,
        f"{scenario['name']} (adopted scenario {code})",
        chosen_strategy,
        result,
        capacities,
        scenario_id=int(scenario["id"]),
        approved_on=day.isoformat(),
    )
    db.execute(
        "UPDATE flow_scenarios SET status = 'adopted', adopted_plan_code = ?,"
        " decided_by = ?, decided_on = ? WHERE id = ?",
        (plan["code"], actor, day.isoformat(), scenario["id"]),
    )
    audit_row(
        db,
        actor,
        "flow_scenario.adopt",
        "flow_scenario",
        int(scenario["id"]),
        {"code": code, "plan": plan["code"]},
    )
    detail = scenario_detail(db, code)
    detail["plan"] = get_plan(db, str(plan["code"]))
    return detail
