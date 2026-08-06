"""Bid-desk operations leaves: scoring to win/loss learning.

Shares the ``bid-desk`` group registered in
:mod:`linenloop.cli.biddesk`. Exit 1 is the negative answer: a
scorecard recommending no_bid, a lost review, deadline risks, an
overview that is not ready. Decision, checklist approval and
submission are second-person or deadline-bound acts, so the actor
flag and the explicit dates matter on those leaves. Money flags
are decimal amounts parsed exactly to integer cents.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    biddesk_checklists,
    biddesk_competitors,
    biddesk_decisions,
    biddesk_lessons,
    biddesk_overview,
    biddesk_reports,
    biddesk_reviews,
    biddesk_scorecards,
    biddesk_submissions,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
sc, dc, cp = biddesk_scorecards, biddesk_decisions, biddesk_competitors
ck, sb, rv = biddesk_checklists, biddesk_submissions, biddesk_reviews
ls, rp, ov = biddesk_lessons, biddesk_reports, biddesk_overview


def _score(db: Database, a: Args) -> Result:
    result = sc.score_scorecard(db, c.actor_from(a), a.code)
    return result, 1 if result["recommendation"] == "no_bid" else 0


def _item_add(db: Database, a: Args) -> Result:
    result = ck.add_item(
        db,
        c.actor_from(a),
        a.checklist,
        a.title,
        a.kind,
        a.owner,
        a.due_on,
        required=not a.optional,
        version_code=a.version or "",
    )
    return result, 0


def _review_add(db: Database, a: Args) -> Result:
    from linenloop.money import parse_cents

    result = rv.add_review(
        db,
        c.actor_from(a),
        a.code,
        a.opportunity,
        a.outcome,
        a.reviewed_on,
        a.reason,
        parse_cents(a.our_price, "our price"),
        a.quality_score_bps,
        a.price_score_bps,
        winning_price_cents=(
            parse_cents(a.winning_price, "winning price") if a.winning_price else 0
        ),
        winning_competitor_code=a.winning_competitor or "",
        feedback=a.feedback or "",
    )
    return result, 1 if result["outcome"] == "lost" else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "scorecard-add": (
                "open a bid/no-bid scorecard for an opportunity",
                call(sc.add_scorecard, "code", "opportunity", "threshold_bps", actor=True),
                c.spec("code! opportunity! threshold-bps:int!"),
            ),
            "criterion-add": (
                "weight and score one criterion with evidence",
                call(
                    sc.add_criterion,
                    "scorecard",
                    "criterion",
                    "weight_bps",
                    "score_bps",
                    "evidence",
                    actor=True,
                ),
                c.spec("scorecard! criterion! weight-bps:int! score-bps:int! evidence!"),
            ),
            "scorecard-score": (
                "score a card exactly (exit 1 when it recommends no_bid)",
                _score,
                c.spec("=code"),
            ),
            "scorecard-decide": (
                "second-person bid, conditional or no_bid decision",
                call(
                    dc.decide_scorecard,
                    "code",
                    "decision",
                    "on",
                    "rationale",
                    actor=True,
                    kw={"conditions": "conditions"},
                ),
                c.spec("=code decision! on! rationale! conditions:default="),
            ),
            "scorecard-show": (
                "one scorecard with criteria and weight total",
                call(sc.scorecard_detail, "code"),
                c.spec("=code"),
            ),
            "competitor-add": (
                "record a rival the desk bids against",
                call(
                    cp.add_competitor,
                    "code",
                    "name",
                    actor=True,
                    kw={
                        "sector_focus": "sector",
                        "typical_discount_bps": "typical_discount_bps",
                        "strengths": "strengths",
                        "weaknesses": "weaknesses",
                    },
                ),
                c.spec(
                    "code! name! sector:default=all typical-discount-bps:int=0",
                    "strengths:default= weaknesses:default=",
                ),
            ),
            "competitor-show": (
                "one competitor with intel and head-to-head history",
                call(cp.competitor_profile, "code"),
                c.spec("=code"),
            ),
            "intel-add": (
                "record dated competitor intelligence with confidence",
                call(
                    cp.add_intel,
                    "competitor",
                    "observed_on",
                    "kind",
                    "confidence_bps",
                    "source",
                    actor=True,
                    money_kw={"estimated_price_cents": ("estimated_price", "estimated price")},
                    kw={"opportunity_code": "opportunity", "note": "note"},
                ),
                c.spec(
                    "competitor! observed-on! kind! confidence-bps:int! source!",
                    "opportunity:default= estimated-price:default=0 note:default=",
                ),
            ),
            "intel-list": (
                "intelligence by competitor, opportunity and kind",
                call(cp.list_intel, "competitor", "opportunity", "kind", "limit"),
                c.spec("competitor opportunity kind @limit"),
            ),
            "checklist-add": (
                "open a submission checklist against a deadline",
                call(ck.add_checklist, "code", "opportunity", "deadline_on", actor=True),
                c.spec("code! opportunity! deadline-on!"),
            ),
            "item-add": (
                "add an owned, dated checklist item (library items bind a version)",
                _item_add,
                c.spec("checklist! title! kind! owner! due-on!", "optional:flag version:default="),
            ),
            "item-move": (
                "complete, waive, block or reopen a checklist item",
                call(
                    ck.move_item,
                    "checklist",
                    "title",
                    "status",
                    actor=True,
                    kw={"on": "on", "evidence": "evidence"},
                ),
                c.spec("checklist! title! status! on:default= evidence:default="),
            ),
            "checklist-move": (
                "start, approve-ready (second person), send back or fail",
                call(sb.move_checklist, "code", "status", actor=True, kw={"on": "on"}),
                c.spec("=code status! on:default="),
            ),
            "checklist-submit": (
                "submit a ready checklist before its deadline",
                call(
                    sb.submit_checklist,
                    "code",
                    "on",
                    "portal_ref",
                    "our_price",
                    actor=True,
                    money=("our_price",),
                ),
                c.spec("=code on! portal-ref! our-price!"),
            ),
            "checklist-show": (
                "one checklist with items and progress",
                call(ck.checklist_detail, "code"),
                c.spec("=code"),
            ),
            "review-add": (
                "record the win/loss review (exit 1 when lost)",
                _review_add,
                c.spec(
                    "code! opportunity! outcome! reviewed-on! reason!",
                    "our-price! quality-score-bps:int! price-score-bps:int!",
                    "winning-price:default= winning-competitor:default=",
                    "feedback:default=",
                ),
            ),
            "review-show": (
                "one review with its lessons and price gap",
                call(rv.review_detail, "code"),
                c.spec("=code"),
            ),
            "reason-analysis": (
                "coded win/loss reasons with average price gaps",
                call(rv.reason_analysis, "outcome"),
                c.spec("outcome"),
            ),
            "lesson-add": (
                "raise a lesson from a review, owned and dated",
                call(
                    ls.add_lesson,
                    "code",
                    "review",
                    "title",
                    "action_kind",
                    "owner",
                    "due_on",
                    actor=True,
                    kw={"block_code": "block"},
                ),
                c.spec("code! review! title! action-kind! owner! due-on!", "block:default="),
            ),
            "lesson-move": (
                "start, complete (library lessons prove it) or drop",
                call(
                    ls.move_lesson,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on", "resulting_version_code": "resulting_version"},
                ),
                c.spec("=code status! on:default= resulting-version:default="),
            ),
            "report-pipeline": (
                "open pipeline by sector or value band, weighted",
                call(rp.pipeline_report, "group_by"),
                c.spec("group-by:default=sector"),
            ),
            "report-win-rate": (
                "decided win rate by sector or value band",
                call(rp.win_rate_report, "group_by"),
                c.spec("group-by:default=sector"),
            ),
            "report-deadlines": (
                "bids due soon without a ready checklist (exit 1 when any)",
                call(rp.deadline_risk, "as_of", "within_days", negative_rows=True),
                c.spec("as-of! within-days:int=14"),
            ),
            "overview": (
                "bid-desk readiness digest (exit 1 when not ready)",
                call(ov.biddesk_overview, "as_of", "window_days", negative_unless_key="ready"),
                c.spec("as-of! window-days:int=30"),
            ),
        },
    )
