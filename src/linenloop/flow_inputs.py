"""Period capacities and link terms: engine inputs from stored rows.

Maintenance/retired nodes serve nothing -- the demand balancing
must move. Scenario scaling and outages apply here, keeping the
engine a pure function. Link ceilings use the serving node's
operating minutes.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop.db import Database, Row
from linenloop.flow_balance import LinkTerms, ServingNode, SourceDemand
from linenloop.flow_common import capacity_over_period
from linenloop.flow_demand import demand_lines, profile_days
from linenloop.flow_networks import nodes_in_network


def period_capacities(
    nodes: list[Row],
    days: int,
    *,
    capacity_scale_bps: dict[int, int] | None = None,
    outage_node_id: int | None = None,
) -> dict[int, ServingNode]:
    """Active nodes' period capacities, optionally scenario-scaled.

    Maintenance and retired nodes serve nothing; their demand is
    exactly what balancing must move elsewhere. Scaling floors, so
    a projected uplift never promises a fractional gram.
    """
    serving: dict[int, ServingNode] = {}
    for node in nodes:
        if node["status"] != "active":
            continue
        node_id = int(node["id"])
        grams = capacity_over_period(
            int(node["capacity_grams_per_hour"]),
            int(node["operating_minutes_per_day"]),
            days,
            int(node["efficiency_bps"]),
        )
        pieces = capacity_over_period(
            int(node["capacity_pieces_per_hour"]),
            int(node["operating_minutes_per_day"]),
            days,
            int(node["efficiency_bps"]),
        )
        scale = (capacity_scale_bps or {}).get(node_id)
        if scale is not None:
            grams = grams * scale // 10000
            pieces = pieces * scale // 10000
        if outage_node_id == node_id:
            grams = 0
            pieces = 0
        serving[node_id] = ServingNode(node_id, str(node["code"]), grams, pieces)
    return serving


def link_terms(
    links: list[Row],
    nodes_by_id: dict[int, Row],
    days: int,
    *,
    transport_scale_bps: int | None = None,
) -> dict[tuple[int, int], LinkTerms]:
    """Directed link ceilings over the period and per-tonne prices.

    A link's period ceiling uses the serving node's operating
    minutes: transport that arrives while the plant is dark does
    not become throughput.
    """
    terms: dict[tuple[int, int], LinkTerms] = {}
    for link in links:
        target = nodes_by_id[int(link["to_node_id"])]
        ceiling = (
            int(link["max_grams_per_hour"]) * int(target["operating_minutes_per_day"]) * days // 60
        )
        cents = int(link["transport_cents_per_tonne"])
        if transport_scale_bps is not None:
            cents = cents * transport_scale_bps // 10000
        terms[(int(link["from_node_id"]), int(link["to_node_id"]))] = LinkTerms(cents, ceiling)
    return terms


def network_inputs(
    db: Database, network_id: int, profile: Row
) -> tuple[list[Row], dict[int, Row], list[SourceDemand], int]:
    """Nodes, lookup, ordered source demand and period days."""
    nodes = nodes_in_network(db, network_id)
    by_id = {int(node["id"]): node for node in nodes}
    days = profile_days(profile)
    capacities = period_capacities(nodes, days)
    sources: list[SourceDemand] = []
    for line in demand_lines(db, int(profile["id"])):
        node_id = int(line["node_id"])
        own = capacities.get(node_id)
        sources.append(
            SourceDemand(
                node_id=node_id,
                code=str(line["node_code"]),
                demand_grams=int(line["demand_grams"]),
                demand_pieces=int(line["demand_pieces"]),
                priority_bps=int(line["priority_bps"]),
                own_capacity_grams=own.capacity_grams if own else 0,
            )
        )
    sources.sort(
        key=lambda s: (
            -s.priority_bps,
            -Fraction(s.demand_grams, s.own_capacity_grams)
            if s.own_capacity_grams > 0
            else Fraction(-1),
            s.code,
        )
    )
    return nodes, by_id, sources, days
