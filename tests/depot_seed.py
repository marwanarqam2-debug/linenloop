"""Seed shapes for the depot round: depot, programmes, kit, welfare.

Worker, agency and garment references are coded strings, so the
seed needs no people records -- that self-containment is the point
of the round. Actors are named per role because several flows are
second-person: sam creates, issues and plans, jo inspects,
confirms, finalises and closes.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    depot_agency,
    depot_cold_ops,
    depot_coldchain,
    depot_demand,
    depot_issues,
    depot_sites,
    depot_uniforms,
    depot_welfare,
)
from linenloop.db import Database

SECOND = "jo"


def depot_world(db: Database) -> None:
    """Active cold-store depot, shifts, uniform, cold, kit, welfare.

    Uniform set: 4 garments, 600 cents a week, 13000 to replace.
    Cold ensemble: 2600 milli-clo against a 2200 requirement.
    Agency kit: 4 garments, 1600 charge, 14500 replacement, 5000
    deposit, 30 in stock.
    """
    depot_sites.add_depot(
        db,
        ACTOR,
        "DPT-1",
        "Northgate Cold Store",
        "cold_store",
        region="north",
        dock_doors=18,
        yard_bays=40,
        locker_count=120,
        shower_count=12,
    )
    depot_sites.set_depot_status(db, ACTOR, "DPT-1", "active")
    depot_sites.add_depot(
        db,
        ACTOR,
        "DPT-2",
        "Riverside Warehouse",
        "warehouse",
        region="south",
        dock_doors=10,
        yard_bays=24,
        locker_count=60,
        shower_count=6,
    )
    depot_sites.set_depot_status(db, ACTOR, "DPT-2", "active")
    depot_sites.add_shift(
        db,
        ACTOR,
        "SH-EARLY",
        "DPT-1",
        "Early shift",
        "early",
        "06:00",
        "14:00",
        "mon,tue,wed,thu,fri",
        40,
        sets_per_person=3,
    )
    depot_sites.add_shift(
        db,
        ACTOR,
        "SH-NIGHT",
        "DPT-1",
        "Night shift",
        "nights",
        "22:00",
        "06:00",
        "mon,tue,wed,thu,fri",
        25,
        sets_per_person=3,
    )
    depot_uniforms.add_programme(db, ACTOR, "UNI-DRV", "DPT-1", "driver", "Driver uniform", 3, 7)
    depot_uniforms.add_line(db, ACTOR, "UNI-DRV", "SHIRT", "Driver shirt", 2, 150, 3000)
    depot_uniforms.add_line(db, ACTOR, "UNI-DRV", "TROUSER", "Driver trouser", 1, 200, 4500)
    depot_uniforms.add_line(db, ACTOR, "UNI-DRV", "HIVIS", "Hi-vis vest", 1, 100, 2500)
    depot_uniforms.set_programme_status(db, ACTOR, "UNI-DRV", "active")
    depot_coldchain.add_programme(
        db,
        ACTOR,
        "COLD-1",
        "DPT-1",
        "Frozen chamber ensemble",
        "frozen",
        -280,
        -200,
        2200,
        60,
        20,
        90,
        max_fail_bps=500,
        weekly_charge_cents=900,
    )
    depot_coldchain.add_garment(db, ACTOR, "COLD-1", "PARKA", "Freezer parka", 1400, 1, 18000)
    depot_coldchain.add_garment(
        db, ACTOR, "COLD-1", "SALOPETTE", "Freezer salopettes", 700, 1, 12000
    )
    depot_coldchain.add_garment(db, ACTOR, "COLD-1", "GLOVE", "Thermal gloves", 200, 2, 2500)
    depot_coldchain.add_garment(db, ACTOR, "COLD-1", "BOOT", "Freezer boots", 300, 1, 9000)
    depot_coldchain.set_programme_status(db, ACTOR, "COLD-1", "active")
    depot_agency.add_kit(
        db,
        ACTOR,
        "KIT-1",
        "DPT-1",
        "AGC-01",
        "warehouse",
        "Agency warehouse kit",
        stock_count=30,
        deposit_cents=5000,
    )
    depot_agency.add_kit_line(db, ACTOR, "KIT-1", "POLO", "Agency polo", 2, 400, 2000)
    depot_agency.add_kit_line(db, ACTOR, "KIT-1", "TROUSER", "Agency trouser", 1, 500, 4500)
    depot_agency.add_kit_line(db, ACTOR, "KIT-1", "BOOT", "Safety boots", 1, 300, 6000)
    depot_agency.set_kit_status(db, ACTOR, "KIT-1", "active")
    depot_welfare.add_service(
        db,
        ACTOR,
        "WEL-1",
        "DPT-1",
        "locker_shower",
        "Locker and shower towels",
        300,
        180,
        2,
        weekly_charge_cents=250,
        replacement_cents=800,
    )
    depot_welfare.set_service_status(db, ACTOR, "WEL-1", "active")


def inspected_cold(db: Database) -> None:
    """1 failure in 40 is 250 bps, inside the 500 ceiling: pass."""
    depot_cold_ops.record_inspection(db, SECOND, "INSP-1", "COLD-1", "2027-01-10", 40, 1)


def issued_uniform(db: Database, code: str = "ISS-1") -> None:
    """Three sets at 600 cents a set: charge 1800."""
    depot_issues.add_issue(
        db,
        ACTOR,
        code,
        "UNI-DRV",
        "DRV-01",
        "Dana Driver",
        "L",
        3,
        "2027-01-04",
        "2027-07-04",
    )


def agency_out(db: Database, code: str = "AGI-1") -> None:
    """One kit out: charge 1600 against a 5000 deposit."""
    depot_agency.issue_kit(
        db,
        ACTOR,
        code,
        "KIT-1",
        "AGW-01",
        "Alex Agency",
        "2027-11-01",
        "2027-12-24",
    )


def peak_plan(db: Database, code: str = "PEAK-1") -> None:
    """83 worker-weeks, peak week 35 against 30 kits in stock."""
    depot_demand.add_plan(
        db,
        ACTOR,
        code,
        "DPT-1",
        "KIT-1",
        "Christmas peak",
        "2027-11-01",
        "2027-12-31",
        50,
        90,
        sets_per_person=3,
    )
    depot_demand.add_plan_line(db, ACTOR, code, "2027-11-01", 20)
    depot_demand.add_plan_line(db, ACTOR, code, "2027-11-08", 35)
    depot_demand.add_plan_line(db, ACTOR, code, "2027-11-15", 28)
