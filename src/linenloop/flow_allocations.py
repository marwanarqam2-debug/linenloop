"""Hand allocations on draft plans, ceiling-checked.

Each addition is refused the moment it would break a gram, piece,
link or demand ceiling, and plan totals recompute from the rows in
the same transaction.
"""

from __future__ import annotations

from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.flow_common import (
    insert_child_row,
    require_count,
    transport_cents,
    utilisation_bps,
)
from linenloop.flow_demand import get_profile
from linenloop.flow_inputs import link_terms, network_inputs, period_capacities
from linenloop.flow_networks import get_node, links_in_network
from linenloop.flow_plans import ALLOCATION_SELECT, get_plan
from linenloop.records import (
    audit_row,
)


def _recompute_totals(db: Database, plan: Row) -> None:
    totals = db.query_one(
        "SELECT COALESCE(SUM(allocated_grams), 0) AS grams,"
        " COALESCE(SUM(transport_cents), 0) AS cents FROM flow_allocations"
        " WHERE plan_id = ?",
        (plan["id"],),
    )
    serving = db.query(
        "SELECT SUM(allocated_grams) AS grams, MAX(capacity_grams) AS capacity"
        " FROM flow_allocations WHERE plan_id = ? GROUP BY serving_node_id",
        (plan["id"],),
    )
    peak = max(
        (utilisation_bps(int(row["grams"]), int(row["capacity"])) for row in serving),
        default=0,
    )
    allocated = int(totals["grams"]) if totals else 0
    db.execute(
        "UPDATE flow_plans SET total_allocated_grams = ?,"
        " total_unallocated_grams = total_demand_grams - ?,"
        " total_transport_cents = ?, peak_utilisation_bps = ? WHERE id = ?",
        (
            allocated,
            allocated,
            int(totals["cents"]) if totals else 0,
            peak,
            plan["id"],
        ),
    )


@mutation
def add_allocation(
    db: Database,
    actor: str,
    plan: str,
    source_node: str,
    serving_node: str,
    grams: int,
    pieces: int = 0,
) -> Row:
    """One hand allocation on a draft plan, ceiling-checked."""
    parent = get_plan(db, plan)
    if parent["status"] != "draft":
        raise StateError(f"flow plan {plan} is {parent['status']}; allocations edit in draft")
    source = get_node(db, source_node)
    serving = get_node(db, serving_node)
    for node, label in ((source, source_node), (serving, serving_node)):
        if int(node["network_id"]) != int(parent["network_id"]):
            raise ConflictError(f"flow node {label} is not in plan {plan}'s network")
    if serving["status"] != "active":
        raise StateError(f"flow node {serving_node} is {serving['status']}; it cannot serve")
    grams = require_count(grams, "allocated grams", 1, 10**12)
    pieces = require_count(pieces, "allocated pieces", 0, 10**9)
    profile = get_profile(db, str(parent["profile_code"]))
    nodes, by_id, sources, days = network_inputs(db, int(parent["network_id"]), profile)
    capacities = period_capacities(nodes, days)
    capacity = capacities[int(serving["id"])]
    demand = {source_.node_id: source_ for source_ in sources}
    if int(source["id"]) not in demand:
        raise ConflictError(f"demand profile asks nothing of node {source_node}")
    existing = db.query(
        "SELECT source_node_id, serving_node_id, allocated_grams, allocated_pieces"
        " FROM flow_allocations WHERE plan_id = ?",
        (parent["id"],),
    )
    if any(
        int(row["source_node_id"]) == int(source["id"])
        and int(row["serving_node_id"]) == int(serving["id"])
        for row in existing
    ):
        raise ConflictError(f"plan {plan} already allocates {source_node} -> {serving_node}")
    source_total = sum(
        int(row["allocated_grams"])
        for row in existing
        if int(row["source_node_id"]) == int(source["id"])
    )
    if source_total + grams > demand[int(source["id"])].demand_grams:
        raise ConflictError(f"allocating {grams}g exceeds node {source_node}'s remaining demand")
    serving_total = sum(
        int(row["allocated_grams"])
        for row in existing
        if int(row["serving_node_id"]) == int(serving["id"])
    )
    if serving_total + grams > capacity.capacity_grams:
        raise ConflictError(
            f"allocating {grams}g over-capacities node {serving_node}"
            f" ({serving_total + grams}g over {capacity.capacity_grams}g)"
        )
    serving_pieces = sum(
        int(row["allocated_pieces"])
        for row in existing
        if int(row["serving_node_id"]) == int(serving["id"])
    )
    if serving_pieces + pieces > capacity.capacity_pieces:
        raise ConflictError(f"allocating {pieces} pieces over-capacities node {serving_node}")
    cents = 0
    if source["id"] != serving["id"]:
        terms = link_terms(links_in_network(db, int(parent["network_id"])), by_id, days)
        link = terms.get((int(source["id"]), int(serving["id"])))
        if link is None:
            raise ConflictError(f"no flow link {source_node} -> {serving_node} to move volume on")
        moved = sum(
            int(row["allocated_grams"])
            for row in existing
            if int(row["source_node_id"]) == int(source["id"])
            and int(row["serving_node_id"]) == int(serving["id"])
        )
        if moved + grams > link.capacity_grams:
            raise ConflictError(
                f"allocating {grams}g exceeds link {source_node} -> {serving_node} ceiling"
            )
        cents = transport_cents(grams, link.cents_per_tonne)
    allocation_id = insert_child_row(
        db,
        "flow_allocations",
        {
            "plan_id": parent["id"],
            "source_node_id": source["id"],
            "serving_node_id": serving["id"],
            "allocated_grams": grams,
            "allocated_pieces": pieces,
            "capacity_grams": capacity.capacity_grams,
            "utilisation_bps": utilisation_bps(grams, capacity.capacity_grams),
            "transport_cents": cents,
        },
    )
    _recompute_totals(db, parent)
    audit_row(
        db,
        actor,
        "flow_allocation.create",
        "flow_plan",
        int(parent["id"]),
        {"plan": plan, "source": source_node, "serving": serving_node, "grams": grams},
    )
    row = db.query_one(f"{ALLOCATION_SELECT} WHERE a.id = ?", (allocation_id,))
    if row is None:  # just-inserted row vanished: broken invariant
        raise StateError("flow row vanished after insert")
    return row
