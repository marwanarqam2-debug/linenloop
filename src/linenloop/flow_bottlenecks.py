"""Bottleneck analysis: which node constrains the system.

A run ranks active nodes by utilisation against a profile, or
against the load a named plan places on them. Queue grams are the
backlog past capacity; wait is the exact-rational estimate. The
constraint is rank one (utilisation, demand, code), and a
constraint at or above 85% enters the constraint history once.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.flow_common import (
    insert_child_row,
    queue_wait_milli_minutes,
    utilisation_bps,
)
from linenloop.flow_demand import require_active_profile
from linenloop.flow_inputs import network_inputs, period_capacities
from linenloop.flow_networks import (
    optional_network_id,
    require_network,
)
from linenloop.flow_plans import get_plan
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

CONSTRAINT_HISTORY_THRESHOLD_BPS = 8500
_RUN_SELECT = (
    "SELECT x.*, n.code AS network_code, p.code AS profile_code,"
    " c.code AS constraint_code FROM flow_bottleneck_runs x"
    " JOIN flow_networks n ON n.id = x.network_id"
    " JOIN flow_demand_profiles p ON p.id = x.profile_id"
    " LEFT JOIN flow_nodes c ON c.id = x.constraint_node_id"
)
_LINE_SELECT = (
    "SELECT l.*, nd.code AS node_code, nd.node_kind AS node_kind"
    " FROM flow_bottleneck_lines l JOIN flow_nodes nd ON nd.id = l.node_id"
)


def get_run(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _RUN_SELECT, code, "bottleneck run")


def run_detail(db: Database, code: str) -> Row:
    run = get_run(db, code)
    run["lines"] = db.query(
        f"{_LINE_SELECT} WHERE l.run_id = ? ORDER BY l.rank_position", (run["id"],)
    )
    return run


def list_runs(db: Database, network: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    network_id = optional_network_id(db, network)
    return list_select(
        db, _RUN_SELECT, "x.analysed_on DESC, x.code", limit, ("x.network_id", network_id)
    )


@mutation
def analyse_bottleneck(
    db: Database,
    actor: str,
    code: str,
    network: str,
    profile: str,
    on: str,
    plan: str = "",
) -> Row:
    code = v.require_code(code, "bottleneck run code")
    parent = require_network(db, network, active=True)
    demand = require_active_profile(db, profile)
    if int(demand["network_id"]) != int(parent["id"]):
        raise ConflictError(f"demand profile {profile} is not in network {network}")
    day = v.parse_date(on, "analysis date")
    nodes, _by_id, sources, days = network_inputs(db, int(parent["id"]), demand)
    serving = period_capacities(nodes, days)
    load: dict[int, int] = {node_id: 0 for node_id in serving}
    plan_id: int | None = None
    if plan.strip():
        chosen = get_plan(db, plan)
        if int(chosen["network_id"]) != int(parent["id"]) or int(chosen["profile_id"]) != int(
            demand["id"]
        ):
            raise ConflictError(f"flow plan {plan} does not balance profile {profile}")
        plan_id = int(chosen["id"])
        for row in db.query(
            "SELECT serving_node_id, SUM(allocated_grams) AS grams"
            " FROM flow_allocations WHERE plan_id = ? GROUP BY serving_node_id",
            (plan_id,),
        ):
            if int(row["serving_node_id"]) in load:
                load[int(row["serving_node_id"])] = int(row["grams"])
    else:
        for source in sources:
            if source.node_id in load:
                load[source.node_id] = source.demand_grams
    hourly = {
        int(node["id"]): int(node["capacity_grams_per_hour"]) * int(node["efficiency_bps"]) // 10000
        for node in nodes
    }
    ranked = sorted(
        serving.values(),
        key=lambda node: (
            -utilisation_bps(load[node.node_id], node.capacity_grams),
            -load[node.node_id],
            node.code,
        ),
    )
    constraint = ranked[0] if ranked else None
    constraint_bps = (
        utilisation_bps(load[constraint.node_id], constraint.capacity_grams) if constraint else 0
    )
    run_id = create_coded(
        db,
        actor,
        "flow_bottleneck_runs",
        "flow_bottleneck_run",
        "bottleneck run",
        {
            "code": code,
            "network_id": parent["id"],
            "profile_id": demand["id"],
            "plan_id": plan_id,
            "analysed_on": day.isoformat(),
            "constraint_node_id": constraint.node_id if constraint else None,
            "constraint_utilisation_bps": constraint_bps,
            "system_capacity_grams_per_hour": sum(hourly[n.node_id] for n in ranked),
            "constraint_capacity_grams_per_hour": (hourly[constraint.node_id] if constraint else 0),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "constraint": constraint.code if constraint else ""},
    )
    for position, node in enumerate(ranked, start=1):
        demand_grams = load[node.node_id]
        insert_child_row(
            db,
            "flow_bottleneck_lines",
            {
                "run_id": run_id,
                "node_id": node.node_id,
                "demand_grams": demand_grams,
                "capacity_grams": node.capacity_grams,
                "utilisation_bps": utilisation_bps(demand_grams, node.capacity_grams),
                "queue_grams": max(0, demand_grams - node.capacity_grams),
                "wait_milli_minutes_per_tonne": queue_wait_milli_minutes(
                    demand_grams, node.capacity_grams, hourly[node.node_id]
                )
                if node.capacity_grams > 0
                else 0,
                "rank_position": position,
                "is_constraint": 1 if position == 1 else 0,
            },
        )
    if constraint is not None and constraint_bps >= CONSTRAINT_HISTORY_THRESHOLD_BPS:
        open_entry = db.query_one(
            "SELECT id FROM flow_constraint_history WHERE network_id = ?"
            " AND node_id = ? AND relieved_on = ''",
            (parent["id"], constraint.node_id),
        )
        if open_entry is None:
            insert_child_row(
                db,
                "flow_constraint_history",
                {
                    "network_id": parent["id"],
                    "node_id": constraint.node_id,
                    "cycle_id": None,
                    "identified_on": day.isoformat(),
                    "relieved_on": "",
                    "utilisation_bps": constraint_bps,
                    "note": f"identified by bottleneck run {code}",
                    "created_by": actor,
                    "created_at": stamp(),
                },
            )
    return run_detail(db, code)


def latest_constraint(db: Database, network_id: int) -> Row | None:
    """The most recent run's constraint for a network, if any."""
    return db.query_one(
        "SELECT x.*, c.code AS constraint_code FROM flow_bottleneck_runs x"
        " LEFT JOIN flow_nodes c ON c.id = x.constraint_node_id"
        " WHERE x.network_id = ? ORDER BY x.analysed_on DESC, x.id DESC LIMIT 1",
        (network_id,),
    )
