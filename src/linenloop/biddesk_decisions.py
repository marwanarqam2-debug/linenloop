"""Scorecard decisions: second-person sign-off against the score.

The scorer never decides their own card. A decision cannot flatly
contradict the recommendation -- bidding against a no_bid needs a
fresh card, not an override -- a conditional decision must state
its conditions, and no decision lands after the tender deadline.
Deciding moves the opportunity in the same transaction: bid and
conditional to writing, no_bid to the honest exit with its win
probability zeroed. Voiding keeps a draft or scored card for the
record instead of deleting the judgement.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_common import require_date_order
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.biddesk_scorecards import DECISIONS, get_scorecard, scorecard_detail
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    require_second_person,
)


@mutation
def decide_scorecard(
    db: Database,
    actor: str,
    code: str,
    decision: str,
    on: str,
    rationale: str,
    conditions: str = "",
) -> Row:
    """Second-person decision; moves the opportunity accordingly."""
    card = get_scorecard(db, code)
    day = v.parse_date(on, "decision date")
    chosen = v.require_choice(decision, DECISIONS, "decision")
    if card["status"] != "scored":
        raise StateError(f"scorecard {code} is {card['status']}, not scored")
    require_second_person(actor, str(card["scorer"]), f"deciding scorecard {code}")
    recommendation = str(card["recommendation"])
    if chosen == "bid" and recommendation == "no_bid":
        raise ConflictError(
            f"scorecard {code} recommends no_bid ({card['total_score_bps']} bps"
            f" against threshold {card['threshold_bps']});"
            " a bid needs a fresh card, not an override"
        )
    if chosen == "conditional" and recommendation == "no_bid":
        raise ConflictError(f"scorecard {code} recommends no_bid; conditional is not available")
    cleaned_conditions = v.optional_text(conditions, "conditions", 500)
    if chosen == "conditional" and not cleaned_conditions:
        raise ValidationError("a conditional decision must state its conditions")
    if chosen != "conditional" and cleaned_conditions:
        raise ValidationError("conditions belong only to a conditional decision")
    opportunity = get_opportunity(db, str(card["opportunity_code"]))
    require_date_order(
        v.parse_date(str(opportunity["discovered_on"]), "discovered date"),
        day,
        "discovered date",
        "decision date",
    )
    if day > v.parse_date(str(opportunity["deadline_on"]), "deadline date"):
        raise ConflictError(
            f"decision date {day} is past the deadline {opportunity['deadline_on']}"
        )
    db.execute(
        "UPDATE biddesk_scorecards SET status = 'decided', decision = ?,"
        " conditions = ?, decided_by = ?, decided_on = ?, rationale = ?"
        " WHERE id = ?",
        (
            chosen,
            cleaned_conditions,
            actor,
            day.isoformat(),
            v.require_text(rationale, "rationale", 500),
            card["id"],
        ),
    )
    target_stage = "no_bid" if chosen == "no_bid" else "writing"
    if opportunity["status"] in ("qualifying", "scoring"):
        db.execute(
            "UPDATE biddesk_opportunities SET status = ?,"
            " win_probability_bps = CASE WHEN ? = 'no_bid'"
            " THEN 0 ELSE win_probability_bps END WHERE id = ?",
            (target_stage, chosen, opportunity["id"]),
        )
    audit_row(
        db,
        actor,
        "biddesk_scorecard.decide",
        "biddesk_scorecard",
        int(card["id"]),
        {"code": code, "decision": chosen, "on": day.isoformat()},
    )
    return scorecard_detail(db, code)


@mutation
def void_scorecard(db: Database, actor: str, code: str, reason: str) -> Row:
    """Void a draft or scored card, keeping it for the record."""
    card = get_scorecard(db, code)
    if card["status"] not in ("draft", "scored"):
        raise StateError(f"scorecard {code} is {card['status']}; it cannot be voided")
    db.execute("UPDATE biddesk_scorecards SET status = 'void' WHERE id = ?", (card["id"],))
    audit_row(
        db,
        actor,
        "biddesk_scorecard.void",
        "biddesk_scorecard",
        int(card["id"]),
        {"code": code, "reason": v.require_text(reason, "void reason")},
    )
    return get_scorecard(db, code)
