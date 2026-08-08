"""Load-balancing plans: generate, approve, adopt, supersede.

A plan allocates one active demand profile under a named strategy
(or ``manual``, built by hand in :mod:`linenloop.flow_allocations`).
Approval and adoption are second-person; a plan with unallocated
demand cannot be approved, because approving a shortfall would
ledger it as a decision nobody made. Adopting supersedes the prior
adopted plan for the profile, audited on both rows.
"""

from __future__ import annotations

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
    links_in_network,
    optional_network_id,
    require_network,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

PLAN_STATUSES = ("draft", "approved", "adopted", "superseded", "rejected")
_PLAN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "rejected"),
    "approved": ("adopted", "rejected"),
    "adopted": ("superseded",),
    "superseded": (),
    "rejected": (),
}
_PLAN_SELECT = (
    "SELECT x.*, n.code AS network_code, p.code AS profile_code"
    " FROM flow_plans x JOIN flow_networks n ON n.id = x.network_id"
    " JOIN flow_demand_profiles p ON p.id = x.profile_id"
)
ALLOCATION_SELECT = (
    "SELECT a.*, s.code AS source_code, t.code AS serving_code"
    " FROM flow_allocations a JOIN flow_nodes s ON s.id = a.source_node_id"
    " JOIN flow_nodes t ON t.id = a.serving_node_id"
)


def get_plan(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _PLAN_SELECT, code, "flow plan")


def plan_detail(db: Database, code: str) -> Row:
    plan = get_plan(db, code)
    plan["allocations"] = db.query(
        f"{ALLOCATION_SELECT} WHERE a.plan_id = ? ORDER BY s.code, t.code", (plan["id"],)
    )
    return plan


def list_plans(
    db: Database, network: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PLAN_STATUSES)
    network_id = optional_network_id(db, network)
    return list_select(
        db,
        _PLAN_SELECT,
        "x.code",
        limit,
        ("x.network_id", network_id),
        ("x.status", cleaned),
    )


def _write_allocations(
    db: Database, plan_id: int, result: AllocationResult, capacities: dict[int, int]
) -> None:
    for row in result.rows:
        capacity = capacities.get(row.serving_node_id, 0)
        insert_child_row(
            db,
            "flow_allocations",
            {
                "plan_id": plan_id,
                "source_node_id": row.source_node_id,
                "serving_node_id": row.serving_node_id,
                "allocated_grams": row.grams,
                "allocated_pieces": row.pieces,
                "capacity_grams": capacity,
                "utilisation_bps": utilisation_bps(row.grams, capacity),
                "transport_cents": row.transport_cents,
            },
        )


def build_plan(
    db: Database,
    actor: str,
    code: str,
    network: Row,
    profile: Row,
    name: str,
    strategy: str,
    result: AllocationResult,
    capacities: dict[int, int],
    *,
    scenario_id: int | None = None,
    approved_on: str = "",
) -> Row:
    """Ledger one allocation result as a plan (draft, or approved).

    Shared by plan generation and scenario adoption so the totals
    a plan carries are computed in exactly one place. An approved
    plan here means the caller already enforced second-person
    adoption of the scenario it came from.
    """
    plan_id = create_coded(
        db,
        actor,
        "flow_plans",
        "flow_plan",
        "flow plan",
        {
            "code": code,
            "network_id": network["id"],
            "profile_id": profile["id"],
            "scenario_id": scenario_id,
            "name": v.require_text(name, "plan name"),
            "strategy": strategy,
            "status": "approved" if approved_on else "draft",
            "total_demand_grams": result.total_demand_grams,
            "total_allocated_grams": result.total_allocated_grams,
            "total_unallocated_grams": result.total_unallocated_grams,
            "total_transport_cents": result.total_transport_cents,
            "peak_utilisation_bps": result.peak_utilisation_bps,
            "approved_by": actor if approved_on else "",
            "approved_on": approved_on,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "strategy": strategy, "allocated_grams": result.total_allocated_grams},
    )
    _write_allocations(db, plan_id, result, capacities)
    return get_plan(db, code)


@mutation
def generate_plan(
    db: Database,
    actor: str,
    code: str,
    network: str,
    profile: str,
    name: str,
    strategy: str = "balanced",
) -> Row:
    code = v.require_code(code, "plan code")
    parent = require_network(db, network, active=True)
    demand = require_active_profile(db, profile)
    if int(demand["network_id"]) != int(parent["id"]):
        raise ConflictError(f"demand profile {profile} is not in network {network}")
    chosen = v.require_choice(strategy, STRATEGIES, "plan strategy")
    nodes, by_id, sources, days = network_inputs(db, int(parent["id"]), demand)
    serving = period_capacities(nodes, days)
    capacities = {node_id: node.capacity_grams for node_id, node in serving.items()}
    if chosen == "manual":
        result = AllocationResult(total_demand_grams=sum(source.demand_grams for source in sources))
    else:
        terms = link_terms(links_in_network(db, int(parent["id"])), by_id, days)
        result = allocate(sources, serving, terms, chosen)
    return build_plan(db, actor, code, parent, demand, name, chosen, result, capacities)


@mutation
def approve_plan(db: Database, actor: str, code: str, on: str) -> Row:
    plan = get_plan(db, code)
    require_second_person(actor, str(plan["created_by"]), f"approving plan {code}")
    if int(plan["total_unallocated_grams"]) > 0:
        raise StateError(
            f"flow plan {code} leaves {plan['total_unallocated_grams']}g unallocated;"
            " it cannot be approved"
        )
    if int(plan["total_allocated_grams"]) <= 0:
        raise StateError(f"flow plan {code} allocates nothing; it cannot be approved")
    day = v.parse_date(on, "approval date")
    move_status(
        db,
        actor,
        "flow_plans",
        "flow_plan",
        "flow plan",
        plan,
        "approved",
        _PLAN_TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat()},
    )
    return get_plan(db, code)


@mutation
def adopt_plan(db: Database, actor: str, code: str, on: str) -> Row:
    plan = get_plan(db, code)
    require_second_person(actor, str(plan["created_by"]), f"adopting plan {code}")
    day = v.parse_date(on, "adoption date")
    if plan["approved_on"] and day.isoformat() < str(plan["approved_on"]):
        raise StateError(f"plan {code} cannot be adopted before it was approved")
    previous = db.query(
        "SELECT * FROM flow_plans WHERE profile_id = ? AND status = 'adopted' AND id <> ?",
        (plan["profile_id"], plan["id"]),
    )
    move_status(
        db,
        actor,
        "flow_plans",
        "flow_plan",
        "flow plan",
        plan,
        "adopted",
        _PLAN_TRANSITIONS,
        extra={"adopted_by": actor, "adopted_on": day.isoformat()},
    )
    for old in previous:
        move_status(
            db,
            actor,
            "flow_plans",
            "flow_plan",
            "flow plan",
            old,
            "superseded",
            _PLAN_TRANSITIONS,
            extra={"superseded_by_code": code},
        )
    return get_plan(db, code)


@mutation
def move_plan(db: Database, actor: str, code: str, status: str, replacement: str = "") -> Row:
    """Reject a draft/approved plan, or supersede an adopted one."""
    plan = get_plan(db, code)
    target = v.require_choice(status, ("rejected", "superseded"), "plan status")
    extra: dict[str, object] = {}
    if target == "superseded":
        if not replacement.strip():
            raise StateError("superseding a plan names its replacement")
        successor = get_plan(db, replacement)
        if successor["status"] != "adopted" or int(successor["network_id"]) != int(
            plan["network_id"]
        ):
            raise StateError(
                f"replacement plan {replacement} is not an adopted plan of this network"
            )
        extra["superseded_by_code"] = replacement.strip()
    move_status(
        db,
        actor,
        "flow_plans",
        "flow_plan",
        "flow plan",
        plan,
        target,
        _PLAN_TRANSITIONS,
        extra=extra,
    )
    return get_plan(db, code)
