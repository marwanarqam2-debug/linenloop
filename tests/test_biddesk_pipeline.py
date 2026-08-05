"""Opportunities, scorecards and competitor intelligence."""

from __future__ import annotations

import pytest

from biddesk_seed import SECOND, biddesk_world, decided_bid, opportunity
from conftest import ACTOR
from linenloop import (
    biddesk_competitors,
    biddesk_decisions,
    biddesk_opportunities,
    biddesk_scorecards,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_opportunity_terms_and_weighted_value(db: Database) -> None:
    opportunity(db)
    row = biddesk_opportunities.get_opportunity(db, "OPP-1")
    assert row["stage"] == "spotted" and row["value_band"] == "medium"
    assert row["weighted_value_cents"] == 4_800_000
    assert row["monthly_value_cents"] == 333_333
    with pytest.raises(ValidationError, match="deadline"):
        biddesk_opportunities.add_opportunity(
            db,
            ACTOR,
            "OPP-BAD",
            "Bad",
            "BUYER",
            "healthcare",
            100,
            12,
            "2027-01-01",
            "2027-02-01",
            "BID-TEAM",
            1000,
        )
    with pytest.raises(ValidationError, match="sector"):
        biddesk_opportunities.add_opportunity(
            db,
            ACTOR,
            "OPP-BAD",
            "Bad",
            "BUYER",
            "retail",
            100,
            12,
            "2027-03-01",
            "2027-02-01",
            "BID-TEAM",
            1000,
        )


def test_stage_guards(db: Database) -> None:
    opportunity(db)
    with pytest.raises(StateError, match="cannot move"):
        biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "writing")
    biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "qualifying")
    biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "scoring")
    with pytest.raises(StateError, match="no decided bid"):
        biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "writing")
    with pytest.raises(StateError, match="checklist"):
        biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "submitted")
    with pytest.raises(StateError, match="review"):
        biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "won")
    moved = biddesk_opportunities.move_opportunity(
        db, ACTOR, "OPP-1", "no_bid", win_probability_bps=9000
    )
    assert moved["stage"] == "no_bid" and moved["win_probability_bps"] == 0


def test_scorecard_exact_scoring(db: Database) -> None:
    decided_bid(db)
    card = biddesk_scorecards.scorecard_detail(db, "SC-1")
    assert card["total_score_bps"] == 6600
    assert card["recommendation"] == "bid" and card["decision"] == "bid"
    assert card["weight_total_bps"] == 10000
    assert biddesk_opportunities.get_opportunity(db, "OPP-1")["stage"] == "writing"


def _card(db: Database, weights: list[tuple[str, int, int]]) -> None:
    opportunity(db)
    biddesk_opportunities.move_opportunity(db, ACTOR, "OPP-1", "qualifying")
    biddesk_scorecards.add_scorecard(db, ACTOR, "SC-1", "OPP-1", 6000)
    for criterion, weight, score in weights:
        biddesk_scorecards.add_criterion(db, ACTOR, "SC-1", criterion, weight, score, "evidence")


def test_weights_must_sum_exactly(db: Database) -> None:
    _card(
        db,
        [
            ("capability", 3000, 8000),
            ("margin", 2500, 7000),
            ("capacity", 2000, 6000),
            ("competition", 2000, 5000),
        ],
    )
    with pytest.raises(ValidationError, match="exactly 10000"):
        biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")


def test_mandatory_criteria_and_count(db: Database) -> None:
    _card(db, [("capability", 5000, 8000), ("capacity", 5000, 6000)])
    with pytest.raises(ValidationError, match="at least 4"):
        biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")

    for criterion in ("competition", "compliance"):
        biddesk_scorecards.add_criterion(db, ACTOR, "SC-1", criterion, 1000, 5000, "e")
    with pytest.raises(ValidationError, match="margin"):
        biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")


def test_conditional_band_and_conditions(db: Database) -> None:
    _card(
        db,
        [
            ("capability", 2500, 6000),
            ("margin", 2500, 5000),
            ("capacity", 2500, 5000),
            ("competition", 2500, 4000),
        ],
    )
    scored = biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")
    assert scored["total_score_bps"] == 5000
    assert scored["recommendation"] == "conditional"
    with pytest.raises(ValidationError, match="conditions"):
        biddesk_decisions.decide_scorecard(db, SECOND, "SC-1", "conditional", "2027-01-20", "maybe")
    decided = biddesk_decisions.decide_scorecard(
        db,
        SECOND,
        "SC-1",
        "conditional",
        "2027-01-20",
        "maybe",
        conditions="Only with a second plant shift",
    )
    assert decided["decision"] == "conditional"
    assert biddesk_opportunities.get_opportunity(db, "OPP-1")["stage"] == "writing"


def test_no_bid_recommendation_cannot_be_overridden(db: Database) -> None:
    _card(
        db,
        [
            ("capability", 2500, 3000),
            ("margin", 2500, 2000),
            ("capacity", 2500, 3000),
            ("competition", 2500, 2000),
        ],
    )
    scored = biddesk_scorecards.score_scorecard(db, ACTOR, "SC-1")
    assert scored["recommendation"] == "no_bid"
    with pytest.raises(ConflictError, match="fresh card"):
        biddesk_decisions.decide_scorecard(db, SECOND, "SC-1", "bid", "2027-01-20", "override")
    with pytest.raises(ConflictError, match="second person"):
        biddesk_decisions.decide_scorecard(db, ACTOR, "SC-1", "no_bid", "2027-01-20", "mine")
    decided = biddesk_decisions.decide_scorecard(
        db, SECOND, "SC-1", "no_bid", "2027-01-20", "Too weak"
    )
    assert decided["decision"] == "no_bid"
    opp = biddesk_opportunities.get_opportunity(db, "OPP-1")
    assert opp["stage"] == "no_bid" and opp["win_probability_bps"] == 0


def test_criterion_duplicates_and_void(db: Database) -> None:
    _card(db, [("capability", 5000, 8000)])
    with pytest.raises(ConflictError, match="already weights"):
        biddesk_scorecards.add_criterion(db, ACTOR, "SC-1", "capability", 1000, 5000, "again")
    voided = biddesk_decisions.void_scorecard(db, ACTOR, "SC-1", "wrong threshold")
    assert voided["status"] == "void"
    with pytest.raises(StateError, match="not draft"):
        biddesk_scorecards.add_criterion(db, ACTOR, "SC-1", "margin", 1000, 5000, "late")


def test_competitor_intel_and_profile(db: Database) -> None:
    biddesk_world(db)
    intel = biddesk_competitors.add_intel(
        db,
        ACTOR,
        "RIV-1",
        "2027-01-15",
        "pricing",
        7000,
        "framework award",
        opportunity_code="OPP-1",
        estimated_price_cents=10_800_000,
    )
    assert intel["gap_to_estimate_cents"] == -1_200_000
    assert intel["gap_to_estimate_bps"] == -1000
    with pytest.raises(ValidationError, match="estimated price"):
        biddesk_competitors.add_intel(db, ACTOR, "RIV-1", "2027-01-16", "pricing", 5000, "rumour")
    with pytest.raises(ValidationError, match="only pricing"):
        biddesk_competitors.add_intel(
            db,
            ACTOR,
            "RIV-1",
            "2027-01-16",
            "capacity",
            5000,
            "visit",
            estimated_price_cents=100,
        )
    profile = biddesk_competitors.competitor_profile(db, "RIV-1")
    assert profile["intel_count"] == 1 and profile["pricing_observations"] == 1
    assert profile["incumbent_open_opportunities"] == 1
    with pytest.raises(StateError, match="incumbent"):
        biddesk_competitors.set_competitor_status(db, ACTOR, "RIV-1", "retired")


def test_intel_sector_focus_conflict(db: Database) -> None:
    biddesk_world(db)
    biddesk_opportunities.add_opportunity(
        db,
        ACTOR,
        "OPP-HOTEL",
        "Hotel",
        "BUYER-H",
        "hospitality",
        5_000_000,
        24,
        "2027-04-01",
        "2027-01-05",
        "BID-TEAM",
        3000,
    )
    with pytest.raises(ConflictError, match="focuses on"):
        biddesk_competitors.add_intel(
            db,
            ACTOR,
            "RIV-1",
            "2027-01-15",
            "capacity",
            5000,
            "visit",
            opportunity_code="OPP-HOTEL",
        )
