"""Checklists, submission, reviews, lessons and reports."""

from __future__ import annotations

import pytest

from biddesk_seed import (
    OUR_PRICE_CENTS,
    SECOND,
    biddesk_world,
    lost_review,
    ready_checklist,
    submitted_bid,
)
from conftest import ACTOR
from linenloop import (
    biddesk_blocks,
    biddesk_checklists,
    biddesk_lessons,
    biddesk_library,
    biddesk_opportunities,
    biddesk_overview,
    biddesk_reports,
    biddesk_reviews,
    biddesk_submissions,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_checklist_ready_and_submit_records_usage(db: Database) -> None:
    biddesk_world(db)
    ready_checklist(db)
    detail = biddesk_checklists.checklist_detail(db, "CHK-1")
    assert detail["status"] == "ready" and detail["progress_bps"] == 10000
    assert detail["required_done"] == 3
    submitted = biddesk_submissions.submit_checklist(
        db, ACTOR, "CHK-1", "2027-02-22", "PORTAL-9", OUR_PRICE_CENTS
    )
    assert submitted["status"] == "submitted"
    opp = biddesk_opportunities.get_opportunity(db, "OPP-1")
    assert opp["stage"] == "submitted" and opp["our_price_cents"] == OUR_PRICE_CENTS
    usage = biddesk_library.list_usage(db, opportunity_code="OPP-1")
    assert len(usage) == 1 and usage[0]["section"] == "Quality answer"


def test_checklist_deadline_and_item_rules(db: Database) -> None:
    biddesk_world(db)
    with pytest.raises(ValidationError, match="after the tender deadline"):
        biddesk_checklists.add_checklist(db, ACTOR, "CHK-X", "OPP-1", "2027-03-02")
    biddesk_checklists.add_checklist(db, ACTOR, "CHK-1", "OPP-1", "2027-02-25")
    with pytest.raises(ValidationError, match="must name its block version"):
        biddesk_checklists.add_item(
            db, ACTOR, "CHK-1", "Quality", "library", "BID-TEAM", "2027-02-20"
        )
    with pytest.raises(ValidationError, match="only library"):
        biddesk_checklists.add_item(
            db,
            ACTOR,
            "CHK-1",
            "Price",
            "pricing",
            "BID-TEAM",
            "2027-02-20",
            version_code="BLK-QUAL-V1",
        )
    biddesk_checklists.add_item(db, ACTOR, "CHK-1", "Price", "pricing", "BID-TEAM", "2027-02-20")
    with pytest.raises(ConflictError, match="cannot be waived"):
        biddesk_checklists.move_item(db, ACTOR, "CHK-1", "Price", "waived")
    with pytest.raises(ValidationError, match="completion date"):
        biddesk_checklists.move_item(db, ACTOR, "CHK-1", "Price", "done")
    with pytest.raises(ConflictError, match="after the deadline"):
        biddesk_checklists.move_item(
            db, ACTOR, "CHK-1", "Price", "done", on="2027-02-26", evidence="late"
        )


def test_ready_needs_second_person_and_pricing_signature(db: Database) -> None:
    biddesk_world(db)
    biddesk_checklists.add_checklist(db, ACTOR, "CHK-1", "OPP-1", "2027-02-25")
    biddesk_checklists.add_item(db, ACTOR, "CHK-1", "Price", "pricing", "BID-TEAM", "2027-02-20")
    biddesk_submissions.move_checklist(db, ACTOR, "CHK-1", "in_progress")
    biddesk_checklists.move_item(
        db, ACTOR, "CHK-1", "Price", "done", on="2027-02-18", evidence="filed"
    )
    with pytest.raises(StateError, match="signature"):
        biddesk_submissions.move_checklist(db, SECOND, "CHK-1", "ready", on="2027-02-21")
    biddesk_checklists.add_item(db, ACTOR, "CHK-1", "Signed", "signature", "BID-TEAM", "2027-02-20")
    biddesk_checklists.move_item(
        db, ACTOR, "CHK-1", "Signed", "done", on="2027-02-18", evidence="filed"
    )
    with pytest.raises(ConflictError, match="second person"):
        biddesk_submissions.move_checklist(db, ACTOR, "CHK-1", "ready", on="2027-02-21")


def test_submit_after_deadline_and_failed(db: Database) -> None:
    biddesk_world(db)
    ready_checklist(db)
    with pytest.raises(ConflictError, match="after the deadline"):
        biddesk_submissions.submit_checklist(
            db, ACTOR, "CHK-1", "2027-02-26", "PORTAL-9", OUR_PRICE_CENTS
        )
    biddesk_submissions.move_checklist(db, ACTOR, "CHK-1", "in_progress")
    failed = biddesk_submissions.move_checklist(db, ACTOR, "CHK-1", "failed", on="2027-02-26")
    assert failed["status"] == "failed" and failed["approved_by"] == ""


def test_lost_review_price_gap_and_outcome(db: Database) -> None:
    lost_review(db)
    review = biddesk_reviews.get_review(db, "REV-1")
    assert review["price_gap_cents"] == 1_500_000
    assert review["price_gap_bps"] == 1500
    assert review["winning_competitor_code"] == "RIV-1"
    opp = biddesk_opportunities.get_opportunity(db, "OPP-1")
    assert opp["stage"] == "lost" and opp["win_probability_bps"] == 0
    analysis = biddesk_reviews.reason_analysis(db, "lost")
    assert analysis[0]["primary_reason"] == "price"
    assert analysis[0]["average_price_gap_bps"] == 1500


def test_review_reconciliation_refusals(db: Database) -> None:
    submitted_bid(db)
    with pytest.raises(ConflictError, match="submitted price"):
        biddesk_reviews.add_review(
            db,
            ACTOR,
            "REV-1",
            "OPP-1",
            "lost",
            "2027-03-15",
            "price",
            1,
            8000,
            5000,
        )
    with pytest.raises(ValidationError, match="winning competitor"):
        biddesk_reviews.add_review(
            db,
            ACTOR,
            "REV-1",
            "OPP-1",
            "lost",
            "2027-03-15",
            "price",
            OUR_PRICE_CENTS,
            8000,
            5000,
            winning_price_cents=10_000_000,
        )
    with pytest.raises(ValidationError, match="no winning competitor"):
        biddesk_reviews.add_review(
            db,
            ACTOR,
            "REV-1",
            "OPP-1",
            "won",
            "2027-03-15",
            "quality",
            OUR_PRICE_CENTS,
            8000,
            5000,
            winning_competitor_code="RIV-1",
        )


def test_won_review_reconciles(db: Database) -> None:
    submitted_bid(db)
    review = biddesk_reviews.add_review(
        db,
        ACTOR,
        "REV-1",
        "OPP-1",
        "won",
        "2027-03-15",
        "quality",
        OUR_PRICE_CENTS,
        9000,
        7000,
    )
    assert review["winning_price_cents"] == OUR_PRICE_CENTS
    assert review["price_gap_cents"] == 0
    opp = biddesk_opportunities.get_opportunity(db, "OPP-1")
    assert opp["stage"] == "won" and opp["win_probability_bps"] == 10000


def test_lesson_library_completion_proves_fresh_version(db: Database) -> None:
    lost_review(db)
    biddesk_lessons.add_lesson(
        db,
        ACTOR,
        "LES-1",
        "REV-1",
        "Sharpen quality evidence",
        "update_block",
        "BID-TEAM",
        "2027-04-15",
        block_code="BLK-QUAL",
    )
    with pytest.raises(ValidationError, match="resulting version"):
        biddesk_lessons.move_lesson(db, ACTOR, "LES-1", "done", on="2027-04-01")
    with pytest.raises(ConflictError, match="before the review"):
        biddesk_lessons.move_lesson(
            db,
            ACTOR,
            "LES-1",
            "done",
            on="2027-04-01",
            resulting_version_code="BLK-QUAL-V1",
        )
    biddesk_library.add_version(
        db,
        ACTOR,
        "BLK-QUAL-V2",
        "BLK-QUAL",
        "We publish monthly audit scores for every hospital client.",
        "2027-09-01",
        "2028-03-01",
    )
    biddesk_library.approve_version(db, SECOND, "BLK-QUAL-V2", "2027-04-01")
    done = biddesk_lessons.move_lesson(
        db,
        ACTOR,
        "LES-1",
        "done",
        on="2027-04-02",
        resulting_version_code="BLK-QUAL-V2",
    )
    assert done["status"] == "done"
    assert done["resulting_version_code"] == "BLK-QUAL-V2"
    assert biddesk_blocks.get_block(db, "BLK-QUAL")["current_version"] == 2


def test_reports_pipeline_winrate_deadlines(db: Database) -> None:
    lost_review(db)
    biddesk_opportunities.add_opportunity(
        db,
        ACTOR,
        "OPP-2",
        "Hotel linen",
        "BUYER-H",
        "hospitality",
        60_000_000,
        48,
        "2027-03-20",
        "2027-02-01",
        "BID-TEAM",
        5000,
    )
    pipeline = {row["group"]: row for row in biddesk_reports.pipeline_report(db)}
    assert pipeline["hospitality"]["opportunities"] == 1
    assert pipeline["hospitality"]["weighted_value_cents"] == 30_000_000
    bands = {row["group"]: row for row in biddesk_reports.pipeline_report(db, "band")}
    assert bands["large"]["opportunities"] == 1
    rates = {row["group"]: row for row in biddesk_reports.win_rate_report(db)}
    assert rates["healthcare"]["decided"] == 1
    assert rates["healthcare"]["win_rate_bps"] == 0
    risks = biddesk_reports.deadline_risk(db, "2027-03-10", 14)
    assert [row["code"] for row in risks] == ["OPP-2"]
    assert risks[0]["risk"] == "no_checklist"
    forecast = biddesk_reports.forecast(db, "2027-03-10")
    assert forecast["open_opportunities"] == 1
    assert forecast["weighted_pipeline_cents"] == 30_000_000


def test_overview_ready_logic(db: Database) -> None:
    lost_review(db)
    biddesk_lessons.add_lesson(
        db,
        ACTOR,
        "LES-1",
        "REV-1",
        "Review pricing",
        "pricing",
        "BID-TEAM",
        "2027-04-15",
    )
    overview = biddesk_overview.biddesk_overview(db, "2027-03-20")
    assert overview["ready"] is True
    assert overview["open_lessons"] == 1 and overview["decided"] == 1
    overview = biddesk_overview.biddesk_overview(db, "2027-04-20")
    assert overview["ready"] is False and overview["overdue_lessons"] == 1
