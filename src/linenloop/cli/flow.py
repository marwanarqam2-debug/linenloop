"""Flow command group: networks, demand and load-balancing plans.

Capacities are grams/hour and pieces/hour, transport cents per
tonne, ratios basis points. Approval/adoption are second-person.
Operations leaves live in :mod:`linenloop.cli.flow_ops`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import flow_allocations, flow_demand, flow_networks, flow_plans
from linenloop.cli import common as c
from linenloop.cli.flow_ops import register_ops

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
nw, dm, pl = flow_networks, flow_demand, flow_plans


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "flow",
        "flow networks, load balancing, bottlenecks and theory of constraints",
    )
    c.register_table(
        group,
        {
            "network-add": (
                "define a multi-site flow network",
                call(
                    nw.add_network,
                    "code",
                    "name",
                    "owner",
                    actor=True,
                    kw={"description": "description"},
                ),
                c.spec("code! name! owner! description:default="),
            ),
            "network-list": (
                "flow networks by status",
                call(nw.list_networks, "status", "limit"),
                c.spec("status @limit"),
            ),
            "network-status": (
                "pause, resume or retire a flow network",
                call(nw.set_network_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "node-add": (
                "add a node with gram/piece hourly capacities",
                call(
                    nw.add_node,
                    "code",
                    "network",
                    "name",
                    "kind",
                    "grams_per_hour",
                    "pieces_per_hour",
                    actor=True,
                    kw={
                        "plant_code": "plant",
                        "operating_minutes_per_day": "operating_minutes",
                        "efficiency_bps": "efficiency_bps",
                    },
                ),
                c.spec(
                    "code! network! name! kind!",
                    "grams-per-hour:int! pieces-per-hour:int!",
                    "plant:default= operating-minutes:int=960 efficiency-bps:int=10000",
                ),
            ),
            "node-list": (
                "flow nodes by network and status",
                call(nw.list_nodes, "network", "status", "limit"),
                c.spec("network status @limit"),
            ),
            "node-status": (
                "send a node to maintenance, return or retire it",
                call(nw.set_node_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "link-add": (
                "directed transport link priced per tonne",
                call(
                    nw.add_link,
                    "network",
                    "from_node",
                    "to_node",
                    "max_grams_per_hour",
                    actor=True,
                    kw={
                        "transport_cents_per_tonne": "cents_per_tonne",
                        "transit_minutes": "transit_minutes",
                    },
                ),
                c.spec(
                    "network! from-node! to-node! max-grams-per-hour:int!",
                    "cents-per-tonne:int=0 transit-minutes:int=0",
                ),
            ),
            "link-list": (
                "transport links by network",
                call(nw.list_links, "network", "limit"),
                c.spec("network @limit"),
            ),
            "profile-add": (
                "define a demand profile over a period",
                call(
                    dm.add_profile,
                    "code",
                    "network",
                    "name",
                    "period_start",
                    "period_end",
                    actor=True,
                    kw={"source": "source"},
                ),
                c.spec("code! network! name! @period source:default=manual"),
            ),
            "profile-list": (
                "demand profiles by network and status",
                call(dm.list_profiles, "network", "status", "limit"),
                c.spec("network status @limit"),
            ),
            "profile-status": (
                "activate (freezes lines) or retire a demand profile",
                call(dm.set_profile_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "demand-add": (
                "ask one node for grams/pieces in a draft profile",
                call(
                    dm.add_demand_line,
                    "profile",
                    "node",
                    "grams",
                    actor=True,
                    kw={"demand_pieces": "pieces", "priority_bps": "priority_bps"},
                ),
                c.spec("profile! node! grams:int! pieces:int=0 priority-bps:int=5000"),
            ),
            "demand-list": (
                "demand lines of one profile with totals",
                call(dm.profile_detail, "code"),
                c.spec("=code"),
            ),
            "plan-generate": (
                "generate a balancing plan (balanced/cheapest/constraint_first/manual)",
                call(
                    pl.generate_plan,
                    "code",
                    "network",
                    "profile",
                    "name",
                    actor=True,
                    kw={"strategy": "strategy"},
                ),
                c.spec("code! network! profile! name! strategy:default=balanced"),
            ),
            "plan-list": (
                "balancing plans by network and status",
                call(pl.list_plans, "network", "status", "limit"),
                c.spec("network status @limit"),
            ),
            "plan-show": (
                "one plan with its allocations",
                call(pl.plan_detail, "code"),
                c.spec("=code"),
            ),
            "allocation-add": (
                "hand-allocate grams on a draft plan (ceilings refused)",
                call(
                    flow_allocations.add_allocation,
                    "plan",
                    "source",
                    "serving",
                    "grams",
                    actor=True,
                    kw={"pieces": "pieces"},
                ),
                c.spec("plan! source! serving! grams:int! pieces:int=0"),
            ),
            "plan-approve": (
                "approve a fully allocated plan (second person, dated)",
                call(pl.approve_plan, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "plan-adopt": (
                "adopt an approved plan (second person; supersedes prior)",
                call(pl.adopt_plan, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
        },
    )
    register_ops(group)
