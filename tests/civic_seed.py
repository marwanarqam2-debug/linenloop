"""Seed shapes for the civic round: framework, budget, programme.

Authority, property and tenancy references are coded strings, so
the seed needs no operational records -- that self-containment is
the point of the round. Actors are named per role because several
flows are second-person: sam creates/records/issues, jo awards,
credits, releases and writes off.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    civic_budgets,
    civic_calloffs,
    civic_credits,
    civic_disclosure,
    civic_frameworks,
    civic_housing,
    civic_procurement,
)
from linenloop.db import Database

SECOND = "jo"


def civic_world(db: Database) -> None:
    """Active framework, allocated budget year, housing, KPI."""
    civic_budgets.add_budget_year(
        db,
        ACTOR,
        "BY-2027",
        "CNCL-01",
        "2027-28",
        "2027-04-01",
        "2028-03-31",
        10_000_001,
    )
    civic_budgets.set_budget_status(db, ACTOR, "BY-2027", "active")
    civic_budgets.allocate_budget(db, ACTOR, "BY-2027", "laundry=6000,packs=2500,voids=1500")
    civic_frameworks.add_framework(
        db,
        ACTOR,
        "FW-1",
        "Laundry services framework",
        "CNCL-01",
        "council",
        "2027-04-01",
        "2031-03-31",
        50_000_000,
    )
    civic_frameworks.set_framework_status(db, ACTOR, "FW-1", "active")
    civic_housing.add_programme(
        db,
        ACTOR,
        "HP-1",
        "Tenancy linen programme",
        "HA-01",
        "2027-04-01",
        "2028-03-31",
        5000,
        pack_unit_cents=12_500,
        void_unit_cents=45_000,
        framework_code="FW-1",
    )
    civic_housing.set_programme_status(db, ACTOR, "HP-1", "active")
    civic_credits.add_kpi(
        db,
        ACTOR,
        "KPI-OT",
        "FW-1",
        "On-time delivery",
        "on_time",
        9800,
        1000,
        floor_bps=9000,
    )


def active_calloff(db: Database, code: str = "CO-1") -> None:
    """Value 1200001 priced exactly by two odd-cent lines."""
    civic_calloffs.add_calloff(
        db,
        ACTOR,
        code,
        "FW-1",
        "Council flat linen 2027-28",
        "rental",
        "2027-04-01",
        "2028-03-31",
        1_200_001,
        budget_code="BY-2027",
    )
    civic_calloffs.add_calloff_line(db, ACTOR, code, "SHEET", 1000, 800)
    civic_calloffs.add_calloff_line(db, ACTOR, code, "TOWEL", 1, 400_001)
    civic_calloffs.move_calloff(db, ACTOR, code, "activate", on="2027-04-01")


def evaluated_lot(db: Database, code: str = "LOT-1") -> None:
    """B wins on weighted score; cheapest bid C is non-compliant."""
    civic_procurement.add_lot(
        db,
        ACTOR,
        code,
        "Laundry lot 1",
        "CNCL-01",
        "laundry",
        2_000_000,
        6000,
        "2027-05-31",
        quality_weight_bps=3000,
        social_weight_bps=1000,
        framework_code="FW-1",
    )
    civic_procurement.move_lot(db, ACTOR, code, "open")
    for bid, bidder, price, quality, social in (
        ("BID-A", "SUP-A", 1_800_000, 8000, 6000),
        ("BID-B", "SUP-B", 1_500_000, 6000, 9000),
        ("BID-C", "SUP-C", 1_200_000, 9000, 9000),
    ):
        civic_procurement.add_bid(
            db,
            ACTOR,
            bid,
            code,
            bidder,
            f"Supplier {bidder}",
            price,
            "2027-05-20",
            quality_bps=quality,
            social_bps=social,
        )
    civic_procurement.move_bid(db, ACTOR, "BID-A", "compliant")
    civic_procurement.move_bid(db, ACTOR, "BID-B", "compliant")
    civic_procurement.move_bid(db, ACTOR, "BID-C", "non_compliant")
    civic_procurement.move_lot(db, ACTOR, code, "evaluate", on="2027-06-05")


def breached_period(db: Database, code: str = "KP-2027-04") -> None:
    """970/1000 on time vs 9800 target: credit 125 bps of 800000."""
    civic_credits.record_period(
        db,
        ACTOR,
        code,
        "KPI-OT",
        "2027-04-01",
        "2027-04-30",
        970,
        1000,
        800_000,
        "2027-05-05",
    )


def disclosure_pack(db: Database, code: str = "FOI-1") -> None:
    """60 pages: 40 released, 10 redacted, 10 withheld, in review."""
    civic_disclosure.add_disclosure(
        db,
        ACTOR,
        code,
        "CNCL-01",
        "REQ-1",
        "Laundry framework spend",
        "2027-04-02",
        "2027-04-30",
    )
    civic_disclosure.add_disclosure_item(
        db, ACTOR, code, "DOC-1", "Framework agreement", "release", 40
    )
    civic_disclosure.add_disclosure_item(
        db,
        ACTOR,
        code,
        "DOC-2",
        "Delivery schedules",
        "redact",
        10,
        exemption="personal_data",
    )
    civic_disclosure.add_disclosure_item(
        db,
        ACTOR,
        code,
        "DOC-3",
        "Pricing schedule",
        "withhold",
        10,
        exemption="commercial_confidentiality",
    )
    civic_disclosure.move_disclosure(db, ACTOR, code, "gathering")
    civic_disclosure.move_disclosure(db, ACTOR, code, "review")
