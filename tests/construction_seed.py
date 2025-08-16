"""Seed shapes for the construction round: site, crews, workers."""

from __future__ import annotations

from conftest import ACTOR, make_customer, make_item, make_plant
from linenloop import (
    construction_hire,
    construction_sites,
    construction_subs,
    construction_welfare,
)
from linenloop.db import Database

SETTLER = "pat"
INSPECTOR = "ivy"
CHECKER = "kim"


def construction_world(db: Database) -> None:
    """NORTH plant, BLD-01 builder, OVR-1 overalls, active SITE-1.

    Crews: electrical 7, carpentry 3, groundworks 5 (headcount 15).
    Workers: W-001 respirator, W-002 standard, W-003 hi-vis.
    """
    make_plant(db)
    make_customer(db, code="BLD-01", name="Builder One", kind="other")
    make_item(
        db,
        code="OVR-1",
        name="Overalls",
        rental_cents=300,
        replacement_cents=4500,
        category="uniform",
    )
    construction_sites.add_site(
        db,
        ACTOR,
        "SITE-1",
        "BLD-01",
        "Tower A",
        "2027-01-01",
        plant_code="NORTH",
        phase="structure",
        soil_class="standard",
        exchange_cadence_days=7,
    )
    construction_sites.set_site_status(db, ACTOR, "SITE-1", "active")
    construction_sites.add_crew(db, ACTOR, "CRW-EL", "SITE-1", "electrical", "Sparks", 7)
    construction_sites.add_crew(db, ACTOR, "CRW-CA", "SITE-1", "carpentry", "Chippies", 3)
    construction_sites.add_crew(db, ACTOR, "CRW-GW", "SITE-1", "groundworks", "Diggers", 5)
    construction_sites.add_worker(
        db,
        ACTOR,
        "W-001",
        "CRW-EL",
        "Wren",
        garment_size="L",
        ppe_profile="respirator",
    )
    construction_sites.add_worker(db, ACTOR, "W-002", "CRW-CA", "Ash", garment_size="M")
    construction_sites.add_worker(db, ACTOR, "W-003", "CRW-GW", "Jo", ppe_profile="hi_vis")


def hire_contract(db: Database, code: str = "HIRE-1") -> None:
    """MIX-1 mixer at 2500c/day, 10000c deposit, reserved to SITE-1."""
    construction_hire.add_hire_item(
        db,
        ACTOR,
        "MIX-1",
        "Cement mixer",
        "plant",
        2500,
        deposit_cents=10000,
        replacement_cents=90000,
        plant_code="NORTH",
    )
    construction_hire.add_hire_contract(
        db, ACTOR, code, "SITE-1", "MIX-1", "2027-02-01", "2027-02-05"
    )


def subcontractor(db: Database, code: str = "SUB-1") -> None:
    """1000 pieces/day at 120c, 5% retention, 5% defect threshold."""
    construction_subs.add_subcontractor(
        db,
        ACTOR,
        code,
        "Overflow Wash",
        1000,
        120,
        retention_bps=500,
        quality_threshold_bps=500,
    )


def welfare_unit(db: Database, code: str = "WEL-1") -> None:
    """Cabin serviced weekly: 800c consumables + 4000c service."""
    construction_welfare.add_welfare_unit(
        db,
        ACTOR,
        code,
        "SITE-1",
        "cabin",
        "Mess cabin",
        "2027-01-01",
        capacity=20,
        service_cadence_days=7,
        towel_par=40,
        consumable_cents_per_service=800,
        service_cents=4000,
    )
