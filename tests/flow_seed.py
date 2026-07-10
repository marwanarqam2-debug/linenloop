"""Seed shapes for the flow round: one network, three nodes, a week.

Capacities are hand-checkable: at 600 operating minutes a day over
the seven-day profile, NORTH (1,000 kg/h) holds 70,000,000g, SOUTH
(500 kg/h) 35,000,000g and EAST (250 kg/h) 17,500,000g. Demand asks
56M/35M/7M grams, so SOUTH is the constraint at 100% and a balanced
plan lands every node at exactly 80% for 18,900 cents of transport.
Actors are named per role because approval, adoption, finalisation
and scenario adoption are second-person: sam drafts, jo decides.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import flow_demand, flow_networks, flow_plans
from linenloop.db import Database

SECOND = "jo"
THIRD = "kim"
NETWORK = "NET-1"
PROFILE = "WK-10"


def flow_world(db: Database) -> None:
    """Network, nodes, links and an active week demand profile."""
    flow_networks.add_network(db, ACTOR, NETWORK, "North region", "OPS", "Three sites")
    flow_networks.add_node(
        db,
        ACTOR,
        "NORTH",
        NETWORK,
        "North plant",
        "plant",
        1_000_000,
        2000,
        operating_minutes_per_day=600,
    )
    flow_networks.add_node(
        db,
        ACTOR,
        "SOUTH",
        NETWORK,
        "South plant",
        "plant",
        500_000,
        1000,
        operating_minutes_per_day=600,
    )
    flow_networks.add_node(
        db,
        ACTOR,
        "EAST",
        NETWORK,
        "East finishing",
        "finishing",
        250_000,
        500,
        operating_minutes_per_day=600,
    )
    for source, target, cents in (
        ("NORTH", "SOUTH", 400),
        ("SOUTH", "NORTH", 400),
        ("NORTH", "EAST", 200),
        ("SOUTH", "EAST", 300),
        ("EAST", "NORTH", 200),
        ("EAST", "SOUTH", 300),
    ):
        flow_networks.add_link(
            db,
            ACTOR,
            NETWORK,
            source,
            target,
            1_000_000,
            transport_cents_per_tonne=cents,
            transit_minutes=90,
        )
    flow_demand.add_profile(
        db,
        ACTOR,
        PROFILE,
        NETWORK,
        "Week 10 contract volume",
        "2027-03-01",
        "2027-03-07",
        source="contract",
    )
    flow_demand.add_demand_line(db, ACTOR, PROFILE, "NORTH", 56_000_000, 70_000)
    flow_demand.add_demand_line(db, ACTOR, PROFILE, "SOUTH", 35_000_000, 35_000)
    flow_demand.add_demand_line(db, ACTOR, PROFILE, "EAST", 7_000_000, 7_000)
    flow_demand.set_profile_status(db, ACTOR, PROFILE, "active")


def balanced_plan(db: Database, code: str = "PLAN-1") -> None:
    flow_plans.generate_plan(
        db, ACTOR, code, NETWORK, PROFILE, "Balanced week 10", strategy="balanced"
    )


def adopted_plan(db: Database, code: str = "PLAN-1") -> None:
    balanced_plan(db, code)
    flow_plans.approve_plan(db, SECOND, code, "2027-02-25")
    flow_plans.adopt_plan(db, SECOND, code, "2027-02-26")


def overload_profile(db: Database, code: str = "PEAK-1") -> None:
    """Demand past total network capacity: 140M asked, 122.5M held."""
    flow_demand.add_profile(
        db,
        ACTOR,
        code,
        NETWORK,
        "Peak week",
        "2027-03-08",
        "2027-03-14",
        source="forecast",
    )
    flow_demand.add_demand_line(db, ACTOR, code, "NORTH", 140_000_000, 10_000)
    flow_demand.set_profile_status(db, ACTOR, code, "active")
