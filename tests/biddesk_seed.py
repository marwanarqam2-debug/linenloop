"""Seed shapes for the biddesk round: library, pipeline, decision.

One approved quality block (sam drafts, jo approves), one
healthcare opportunity estimated at 12,000,000 cents whose
scorecard totals exactly 6600 bps against a 6000 threshold
(capability 3000x8000, margin 2500x7000, capacity 2000x6000,
competition 2500x5000), decided bid by jo, and one healthcare
competitor. Helpers carry the bid through checklist submission
at 11,500,000 cents and a lost review against a 10,000,000-cent
winner: a 1,500,000-cent, 1500-bps price gap.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    biddesk_blocks,
    biddesk_checklists,
    biddesk_competitors,
    biddesk_decisions,
    biddesk_library,
    biddesk_opportunities,
    biddesk_reviews,
    biddesk_scorecards,
    biddesk_submissions,
)
from linenloop.db import Database

SECOND = "jo"
OUR_PRICE_CENTS = 11_500_000
WINNING_PRICE_CENTS = 10_000_000


def approved_block(db: Database) -> None:
    biddesk_blocks.add_block(
        db,
        ACTOR,
        "BLK-QUAL",
        "Quality management",
        "quality",
        "BID-TEAM",
        sector_name="healthcare",
    )
    biddesk_library.add_version(
        db,
        ACTOR,
        "BLK-QUAL-V1",
        "BLK-QUAL",
        "We audit every wash load and publish the results monthly.",
        "2027-06-01",
        "2027-12-01",
    )
    biddesk_library.approve_version(db, SECOND, "BLK-QUAL-V1", "2027-01-10")


def opportunity(db: Database, code: str = "OPP-1") -> None:
    biddesk_opportunities.add_opportunity(
        db,
        ACTOR,
        code,
        "Regional hospital linen",
        "BUYER-HOSP",
        "healthcare",
        12_000_000,
        36,
        "2027-03-01",
        "2027-01-05",
        "BID-TEAM",
        4000,
        incumbent="RIV-1",
    )


def decided_bid(db: Database) -> None:
    """OPP-1 in writing behind a 6600-bps decided-bid scorecard."""
    opportunity(db)
    biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "qualifying")
    biddesk_scorecards.add_scorecard(db, ACTOR, "SC-1", "OPP-1", 6000)
    for criterion, weight, score in (
        ("capability", 3000, 8000),
        ("margin", 2500, 7000),
        ("capacity", 2000, 6000),
        ("competition", 2500, 5000),
    ):
        biddesk_scorecards.add_criterion(
            db, ACTOR, "SC-1", criterion, weight, score, f"{criterion} evidence"
        )
    biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")
    biddesk_decisions.decide_scorecard(
        db, SECOND, "SC-1", "bid", "2027-01-20", "Strong fit at a workable margin"
    )


def competitor(db: Database) -> None:
    biddesk_competitors.add_competitor(
        db,
        ACTOR,
        "RIV-1",
        "Rival Laundry Group",
        sector_focus="healthcare",
        typical_discount_bps=800,
        strengths="Incumbent plant nearby",
        weaknesses="Ageing fleet",
    )


def biddesk_world(db: Database) -> None:
    approved_block(db)
    competitor(db)
    decided_bid(db)


def ready_checklist(db: Database) -> None:
    """CHK-1 approved ready by jo, library item bound to BLK-QUAL-V1."""
    biddesk_checklists.add_checklist(db, ACTOR, "CHK-1", "OPP-1", "2027-02-25")
    biddesk_checklists.add_item(
        db, ACTOR, "CHK-1", "Price schedule", "pricing", "BID-TEAM", "2027-02-20"
    )
    biddesk_checklists.add_item(
        db, ACTOR, "CHK-1", "Signed form", "signature", "BID-TEAM", "2027-02-20"
    )
    biddesk_checklists.add_item(
        db,
        ACTOR,
        "CHK-1",
        "Quality answer",
        "library",
        "BID-TEAM",
        "2027-02-20",
        version_code="BLK-QUAL-V1",
    )
    biddesk_checklists.add_item(
        db,
        ACTOR,
        "CHK-1",
        "Site photos",
        "document",
        "BID-TEAM",
        "2027-02-20",
        required=False,
    )
    biddesk_submissions.move_checklist(db, ACTOR, "CHK-1", "in_progress")
    for title in ("Price schedule", "Signed form", "Quality answer"):
        biddesk_checklists.move_item(
            db, ACTOR, "CHK-1", title, "done", on="2027-02-18", evidence="filed"
        )
    biddesk_checklists.move_item(db, ACTOR, "CHK-1", "Site photos", "waived")
    biddesk_submissions.move_checklist(db, SECOND, "CHK-1", "ready", on="2027-02-21")


def submitted_bid(db: Database) -> None:
    biddesk_world(db)
    ready_checklist(db)
    biddesk_submissions.submit_checklist(
        db, ACTOR, "CHK-1", "2027-02-22", "PORTAL-9", OUR_PRICE_CENTS
    )


def lost_review(db: Database) -> None:
    submitted_bid(db)
    biddesk_reviews.add_review(
        db,
        ACTOR,
        "REV-1",
        "OPP-1",
        "lost",
        "2027-03-15",
        "price",
        OUR_PRICE_CENTS,
        8200,
        5400,
        winning_price_cents=WINNING_PRICE_CENTS,
        winning_competitor_code="RIV-1",
        feedback="Quality praised; price decisive",
    )
