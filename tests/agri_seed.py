"""Seed shapes for the agri round: holding, sites, cohort, programme.

Customer references are coded strings, so the seed needs no
operational records -- that self-containment is the point of the
round. Actors are named per role because several flows are
second-person: sam issues/plans/assesses/audits, jo closes,
approves and decides.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    agri_accommodation,
    agri_audits,
    agri_cohorts,
    agri_holdings,
    agri_hygiene,
    agri_issues,
    agri_peak,
    agri_soil,
)
from linenloop.db import Database

SECOND = "jo"


def agri_world(db: Database) -> None:
    """Active mixed holding, packhouse + food-factory sites, cohort."""
    agri_holdings.add_holding(db, ACTOR, "HLD-1", "Fenland Growers", "FARM-01", "Fenland", "mixed")
    agri_holdings.set_holding_status(db, ACTOR, "HLD-1", "active")
    agri_holdings.add_site(
        db,
        ACTOR,
        "SITE-PACK",
        "HLD-1",
        "North packhouse",
        "field_packhouse",
        120,
        area_centihectares=45_000,
    )
    agri_holdings.add_site(db, ACTOR, "SITE-FOOD", "HLD-1", "Ready-meals hall", "food_factory", 80)
    agri_cohorts.add_cohort(
        db,
        ACTOR,
        "COH-HARVEST",
        "SITE-PACK",
        "Harvest crew",
        "2027-harvest",
        "2027-06-01",
        "2027-09-30",
        60,
        sets_per_worker=3,
    )
    agri_cohorts.set_cohort_status(db, ACTOR, "COH-HARVEST", "active")
    agri_hygiene.add_programme(
        db,
        ACTOR,
        "PRG-HC",
        "SITE-FOOD",
        "High-care whites",
        "high_care",
        "aprons",
        40,
        2,
        350,
        "2027-01-01",
        "2027-12-31",
        operating_days_per_week=6,
        pass_threshold_bps=9000,
        audit_interval_days=30,
    )
    agri_hygiene.set_programme_status(db, ACTOR, "PRG-HC", "active")


def settled_issue(db: Database, code: str = "ISS-1") -> None:
    """180 overalls issued, 170 returned, 10 lost at 80% replacement."""
    agri_issues.add_issue(
        db,
        ACTOR,
        code,
        "COH-HARVEST",
        "overalls",
        180,
        2_500,
        "2027-06-01",
        replacement_bps=8000,
    )
    agri_issues.record_return(db, ACTOR, code, 170, 10, "2027-09-28")


def failed_audit(db: Database, code: str = "AUD-1") -> None:
    """17 of 20 checks: 8500 bps against a 9000 threshold."""
    agri_audits.record_audit(
        db, ACTOR, code, "PRG-HC", "2027-03-01", 20, 17, corrective_due_on="2027-03-15"
    )


def draft_peak_plan(db: Database, code: str = "PEAK-1") -> None:
    """Forecast 600006 pieces against 500000 capacity: shortfall."""
    agri_peak.add_plan(
        db,
        ACTOR,
        code,
        "HLD-1",
        "Harvest peak 2027",
        "2027-harvest",
        "2027-07-01",
        "2027-08-31",
        2_000,
        9_000,
        500_000,
    )
    agri_peak.add_line(db, ACTOR, code, "2027-07-05", 100_001)
    agri_peak.add_line(db, ACTOR, code, "2027-07-12", 200_002)
    agri_peak.add_line(db, ACTOR, code, "2027-07-19", 300_003)


def assessed_charge(db: Database, code: str = "SOIL-1") -> None:
    """Odd-cent grade bases, 12.5% surcharge split exactly."""
    agri_soil.add_charge(db, ACTOR, code, "SITE-PACK", "Harvest soil", surcharge_bps=1250)
    agri_soil.add_line(db, ACTOR, code, "light", 101, 111)
    agri_soil.add_line(db, ACTOR, code, "heavy", 57, 333)
    agri_soil.add_line(db, ACTOR, code, "chemical", 13, 999)
    agri_soil.assess_charge(db, ACTOR, code, "2027-08-01")


def occupied_block(db: Database, code: str = "BLK-1") -> None:
    """60 beds, 2 sets, 2 changes: 50 occupied = 200 pieces/week."""
    agri_accommodation.add_block(
        db,
        ACTOR,
        code,
        "SITE-PACK",
        "Harvest hostel",
        60,
        180,
        "2027-06-01",
        "2027-09-30",
        sets_per_bed=2,
        changes_per_week=2,
    )
    agri_accommodation.set_block_status(db, ACTOR, code, "active")
    agri_accommodation.record_week(db, ACTOR, code, "2027-06-07", 50)
    agri_accommodation.record_week(db, ACTOR, code, "2027-06-14", 60)
