"""Shared seeding for the care & education tests, in one place.

Everything seeds through domain creators: a care-home customer and a
school customer, institutions with safeguarding on, houses, the
three segregation rules, residents/students with stated billing
splits, bags and labelled garments. Amounts below are then exact.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    careedu_calendar,
    careedu_collections,
    careedu_garments,
    careedu_institutions,
    careedu_people,
    careedu_safeguarding,
    careedu_subscriptions,
)
from linenloop.customers import add_customer
from linenloop.db import Database, Row
from linenloop.items import add_item


def care_home(db: Database, code: str = "CARE-1") -> Row:
    add_customer(db, ACTOR, "CUST-CARE", "Care operator", "care_home")
    return careedu_institutions.add_institution(
        db, ACTOR, code, "CUST-CARE", "care_home", "North Care Home", 1, 90
    )


def school(db: Database, code: str = "SCH-1") -> Row:
    add_customer(db, ACTOR, "CUST-SCH", "School trust", "other")
    return careedu_institutions.add_institution(
        db, ACTOR, code, "CUST-SCH", "school", "North School", 1, 60
    )


def segregation_rules(db: Database, institution: str = "CARE-1") -> None:
    careedu_institutions.add_segregation_rule(
        db, ACTOR, f"{institution}-STD", institution, "standard", "standard", 20000, 0
    )
    careedu_institutions.add_segregation_rule(
        db, ACTOR, f"{institution}-DEL", institution, "delicate", "delicate", 10000, 0
    )
    careedu_institutions.add_segregation_rule(
        db,
        ACTOR,
        f"{institution}-INF",
        institution,
        "infectious",
        "thermal_disinfect",
        15000,
        1,
    )


def resident(
    db: Database,
    code: str = "RES-1",
    institution: str = "CARE-1",
    billing_mode: str = "split",
    split_bps: int = 4000,
    house: str = "",
) -> Row:
    return careedu_people.add_person(
        db,
        ACTOR,
        code,
        institution,
        "resident",
        house,
        "R12",
        billing_mode,
        split_bps,
        "2027-01-01",
    )


def student(db: Database, code: str = "STU-1", institution: str = "SCH-1") -> Row:
    return careedu_people.add_person(
        db, ACTOR, code, institution, "student", "", "B7", "self", 10000, "2027-01-01"
    )


def bag_and_garment(db: Database, person: str = "RES-1") -> Row:
    careedu_garments.add_bag(db, ACTOR, "BAG-1", person, "personal", "standard", 8000)
    return careedu_garments.add_garment(
        db, ACTOR, "GAR-1", person, "BAG-1", "", "daywear", "LBL-1", 2500
    )


def ready_collection(db: Database, code: str = "COL-1", pieces: int = 4) -> Row:
    """A standard collection for RES-1 moved to ready, due 2027-01-10."""
    careedu_collections.add_collection(
        db,
        ACTOR,
        code,
        "CARE-1",
        "RES-1",
        "BAG-1",
        "standard",
        pieces,
        3000,
        0,
        "2027-01-05",
        "2027-01-10",
    )
    careedu_collections.set_collection_status(db, ACTOR, code, "in_process", "2027-01-06")
    return careedu_collections.set_collection_status(db, ACTOR, code, "ready", "2027-01-08")


def collector(db: Database, code: str = "COLR-1", person: str = "RES-1") -> Row:
    return careedu_safeguarding.add_collector(
        db,
        ACTOR,
        code,
        "CARE-1",
        person,
        "FAM-9",
        "family",
        "2027-01-01",
        "2027-12-31",
    )


def term_calendar(db: Database, institution: str = "SCH-1") -> None:
    careedu_calendar.add_term(
        db,
        ACTOR,
        "TERM-1",
        institution,
        "term",
        "Spring term",
        "2027-01-01",
        "2027-03-31",
        10000,
        10000,
    )
    careedu_calendar.add_term(
        db,
        ACTOR,
        "HOL-1",
        institution,
        "holiday",
        "Easter break",
        "2027-04-01",
        "2027-04-14",
        2000,
        3000,
    )


def sheet_item(db: Database) -> Row:
    return add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400)


def plan_and_subscription(db: Database) -> Row:
    """Plan: 2000c, 10 credits/30 days, rollover cap 3, overage 250c."""
    careedu_subscriptions.add_plan(
        db, ACTOR, "PLAN-1", "SCH-1", "Student weekly", 2000, 10, 30, 3, 250
    )
    return careedu_subscriptions.add_subscription(
        db, ACTOR, "SUB-1", "STU-1", "PLAN-1", "2027-01-01", "2027-06-30"
    )
