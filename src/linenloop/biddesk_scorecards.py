"""Bid/no-bid scorecards: weighted criteria, exact scoring.

A scorecard is the desk's structured judgement on one opportunity.
Criteria come from a closed vocabulary -- strategic fit, capability,
capacity, margin, competition, relationship, delivery risk,
compliance -- each weighted in basis points and scored in basis
points with written evidence. Scoring refuses unless the weights
sum to exactly 10000, at least four criteria are present, and the
mandatory capability and margin criteria are among them: a card
that never asks "can we deliver it, and does it pay?" is theatre.
The total is exact weighted arithmetic rounded once. Against the
card's threshold it recommends bid, conditional (within 1000 bps
below threshold) or no_bid. The decision is a second-person sign-
off -- the scorer never decides their own card -- and it cannot
flatly contradict the recommendation: bidding against a no_bid
recommendation needs a fresh card, not an override, while a
conditional decision must state its conditions. Deciding moves
the opportunity: bid and conditional to writing, no_bid to the
honest exit.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_common import (
    CRITERIA,
    MANDATORY_CRITERIA,
    insert_child_row,
    require_bps,
    weighted_score_bps,
)
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

CARD_STATUSES = ("draft", "scored", "decided", "void")
DECISIONS = ("bid", "conditional", "no_bid")
CONDITIONAL_BAND_BPS = 1000
MIN_CRITERIA = 4
_CARD_SELECT = (
    "SELECT x.*, o.code AS opportunity_code, o.status AS opportunity_stage,"
    " o.sector AS opportunity_sector FROM biddesk_scorecards x"
    " JOIN biddesk_opportunities o ON o.id = x.opportunity_id"
)


@mutation
def add_scorecard(
    db: Database, actor: str, code: str, opportunity_code: str, threshold_bps: int
) -> Row:
    code = v.require_code(code, "scorecard code")
    opportunity = get_opportunity(db, opportunity_code)
    if opportunity["status"] not in ("qualifying", "scoring"):
        raise StateError(
            f"opportunity {opportunity_code} is {opportunity['status']};"
            " scorecards open while qualifying or scoring"
        )
    create_coded(
        db,
        actor,
        "biddesk_scorecards",
        "biddesk_scorecard",
        "scorecard",
        {
            "code": code,
            "opportunity_id": opportunity["id"],
            "threshold_bps": v.require_int(
                require_bps(threshold_bps, "threshold bps"), "threshold bps", 1, 10000
            ),
            "scorer": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "opportunity": opportunity_code},
    )
    return get_scorecard(db, code)


def get_scorecard(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CARD_SELECT, code, "scorecard")


def list_scorecards(
    db: Database,
    status: str | None = None,
    opportunity_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CARD_STATUSES)
    opportunity = v.require_code(opportunity_code, "opportunity code") if opportunity_code else None
    return list_select(
        db,
        _CARD_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("o.code", opportunity),
    )


def criteria_of(db: Database, scorecard_id: int) -> list[Row]:
    return db.query(
        "SELECT criterion, weight_bps, score_bps, evidence"
        " FROM biddesk_scorecard_criteria WHERE scorecard_id = ?"
        " ORDER BY criterion",
        (scorecard_id,),
    )


def scorecard_detail(db: Database, code: str) -> Row:
    card = get_scorecard(db, code)
    criteria = criteria_of(db, int(card["id"]))
    for row in criteria:
        row["contribution_bps"] = int(row["weight_bps"]) * int(row["score_bps"]) // 10000
    card["criteria"] = criteria
    card["weight_total_bps"] = sum(int(row["weight_bps"]) for row in criteria)
    return card


@mutation
def add_criterion(
    db: Database,
    actor: str,
    scorecard_code: str,
    criterion: str,
    weight_bps: int,
    score_bps: int,
    evidence: str,
) -> Row:
    card = get_scorecard(db, scorecard_code)
    if card["status"] != "draft":
        raise StateError(f"scorecard {scorecard_code} is {card['status']}, not draft")
    name = v.require_choice(criterion, CRITERIA, "criterion")
    weight = v.require_int(require_bps(weight_bps, "weight bps"), "weight bps", 1, 10000)
    existing = db.query_one(
        "SELECT id FROM biddesk_scorecard_criteria WHERE scorecard_id = ? AND criterion = ?",
        (card["id"], name),
    )
    if existing:
        raise ConflictError(f"scorecard {scorecard_code} already weights {name}")
    row_id = insert_child_row(
        db,
        "biddesk_scorecard_criteria",
        {
            "scorecard_id": card["id"],
            "criterion": name,
            "weight_bps": weight,
            "score_bps": require_bps(score_bps, "score bps"),
            "evidence": v.require_text(evidence, "evidence", 500),
        },
    )
    audit_row(
        db,
        actor,
        "biddesk_scorecard.criterion",
        "biddesk_scorecard",
        int(card["id"]),
        {"code": scorecard_code, "criterion": name, "weight_bps": weight},
    )
    row = db.query_one("SELECT * FROM biddesk_scorecard_criteria WHERE id = ?", (row_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("criterion row vanished after insert")
    row["scorecard_code"] = scorecard_code
    return row


def recommendation_for(total_bps: int, threshold_bps: int) -> str:
    """Bid at threshold, conditional within the band below, else no."""
    if total_bps >= threshold_bps:
        return "bid"
    if total_bps >= threshold_bps - CONDITIONAL_BAND_BPS:
        return "conditional"
    return "no_bid"


@mutation
def score_scorecard(db: Database, actor: str, code: str) -> Row:
    """Score a draft card exactly, or refuse naming the defect."""
    card = get_scorecard(db, code)
    if card["status"] != "draft":
        raise StateError(f"scorecard {code} is {card['status']}, not draft")
    criteria = criteria_of(db, int(card["id"]))
    if len(criteria) < MIN_CRITERIA:
        raise ValidationError(
            f"scorecard {code} has {len(criteria)} criteria; at least {MIN_CRITERIA} are required"
        )
    names = {str(row["criterion"]) for row in criteria}
    missing = [name for name in MANDATORY_CRITERIA if name not in names]
    if missing:
        raise ValidationError(f"scorecard {code} misses mandatory criteria: {', '.join(missing)}")
    weight_total = sum(int(row["weight_bps"]) for row in criteria)
    if weight_total != 10000:
        raise ValidationError(
            f"scorecard {code} weights sum to {weight_total} bps; they must sum to exactly 10000"
        )
    total = weighted_score_bps(criteria)
    recommendation = recommendation_for(total, int(card["threshold_bps"]))
    db.execute(
        "UPDATE biddesk_scorecards SET status = 'scored', total_score_bps = ?,"
        " recommendation = ? WHERE id = ?",
        (total, recommendation, card["id"]),
    )
    audit_row(
        db,
        actor,
        "biddesk_scorecard.score",
        "biddesk_scorecard",
        int(card["id"]),
        {"code": code, "total_score_bps": total, "recommendation": recommendation},
    )
    return scorecard_detail(db, code)
