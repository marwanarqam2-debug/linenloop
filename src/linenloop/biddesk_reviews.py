"""Win/loss reviews: coded reasons and the exact price gap.

Every submitted bid ends with a review, win or lose, because the
desk's memory is otherwise anecdote. The review codes the primary
reason from a closed vocabulary, records the buyer's quality and
price scores in basis points, and measures the price gap exactly:
our price minus the winning price in integer cents, and that gap
as basis points of the winning price. A win must reconcile -- the
winning price is our price and no competitor won -- while a loss
names the winning competitor whenever the winning price is known,
so competitor profiles accumulate real head-to-head history. The
review is also the only door to won/lost on the pipeline, stamping
the outcome, prices and probability in the same transaction.
Reason analysis then reads across reviews: counts by coded reason
and outcome, average gaps, so "we lose on price" becomes a number
with a denominator.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.biddesk_common import (
    REASONS,
    price_gap,
    require_bps,
    require_cents,
    require_date_order,
)
from linenloop.biddesk_competitors import get_competitor
from linenloop.biddesk_opportunities import apply_outcome, get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

OUTCOMES = ("won", "lost")
_REVIEW_SELECT = (
    "SELECT x.*, o.code AS opportunity_code, o.sector AS opportunity_sector,"
    " o.estimated_value_cents AS opportunity_estimate_cents,"
    " c.code AS winning_competitor_code FROM biddesk_reviews x"
    " JOIN biddesk_opportunities o ON o.id = x.opportunity_id"
    " LEFT JOIN biddesk_competitors c ON c.id = x.winning_competitor_id"
)


@mutation
def add_review(
    db: Database,
    actor: str,
    code: str,
    opportunity_code: str,
    outcome: str,
    reviewed_on: str,
    primary_reason: str,
    our_price_cents: int,
    quality_score_bps: int,
    price_score_bps: int,
    winning_price_cents: int = 0,
    winning_competitor_code: str = "",
    feedback: str = "",
) -> Row:
    code = v.require_code(code, "review code")
    opportunity = get_opportunity(db, opportunity_code)
    if opportunity["status"] != "submitted":
        raise StateError(
            f"opportunity {opportunity_code} is {opportunity['status']};"
            " only a submitted bid can be reviewed"
        )
    existing = db.query_one(
        "SELECT code FROM biddesk_reviews WHERE opportunity_id = ?", (opportunity["id"],)
    )
    if existing:
        raise ConflictError(f"opportunity {opportunity_code} already has review {existing['code']}")
    cleaned_outcome = v.require_choice(outcome, OUTCOMES, "outcome")
    reason = v.require_choice(primary_reason, REASONS, "primary reason")
    day = v.parse_date(reviewed_on, "review date")
    submitted = v.parse_date(str(opportunity["submitted_on"]), "submission date")
    require_date_order(submitted, day, "submission date", "review date")
    our_price = require_cents(our_price_cents, "our price cents", 1)
    submitted_price = int(opportunity["our_price_cents"])
    if submitted_price and our_price != submitted_price:
        raise ConflictError(
            f"our price {our_price} cents disagrees with the submitted"
            f" price {submitted_price} cents"
        )
    winning_price = require_cents(winning_price_cents, "winning price cents", 0)
    competitor_id: int | None = None
    if cleaned_outcome == "won":
        if winning_competitor_code.strip():
            raise ValidationError("a won review names no winning competitor; we won")
        if winning_price and winning_price != our_price:
            raise ConflictError("on a win the winning price is our price")
        winning_price = our_price
        if reason in ("price", "incumbency"):
            raise ValidationError(f"a win is not explained by {reason}; code what won it")
    else:
        if winning_price and not winning_competitor_code.strip():
            raise ValidationError("a known winning price must name the winning competitor")
        if winning_competitor_code.strip():
            competitor_id = int(get_competitor(db, winning_competitor_code)["id"])
    gap_cents, gap_bps = price_gap(our_price, winning_price)
    create_coded(
        db,
        actor,
        "biddesk_reviews",
        "biddesk_review",
        "win/loss review",
        {
            "code": code,
            "opportunity_id": opportunity["id"],
            "outcome": cleaned_outcome,
            "reviewed_on": day.isoformat(),
            "reviewer": actor,
            "primary_reason": reason,
            "our_price_cents": our_price,
            "winning_price_cents": winning_price,
            "winning_competitor_id": competitor_id,
            "price_gap_cents": gap_cents,
            "price_gap_bps": gap_bps,
            "quality_score_bps": require_bps(quality_score_bps, "quality score bps"),
            "price_score_bps": require_bps(price_score_bps, "price score bps"),
            "feedback": v.optional_text(feedback, "feedback", 1000),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "opportunity": opportunity_code, "outcome": cleaned_outcome},
    )
    apply_outcome(
        db, actor, opportunity, cleaned_outcome, day.isoformat(), our_price, winning_price
    )
    return get_review(db, code)


def get_review(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _REVIEW_SELECT, code, "win/loss review")


def list_reviews(
    db: Database,
    outcome: str | None = None,
    reason: str | None = None,
    sector_name: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, outcome, OUTCOMES)
    cleaned_reason = v.require_choice(reason, REASONS, "primary reason") if reason else None
    from linenloop.biddesk_common import sector

    sec = sector(sector_name) if sector_name else None
    return list_select(
        db,
        _REVIEW_SELECT,
        "x.reviewed_on, x.code",
        limit,
        ("x.outcome", cleaned),
        ("x.primary_reason", cleaned_reason),
        ("o.sector", sec),
    )


def review_detail(db: Database, code: str) -> Row:
    review = get_review(db, code)
    review["lessons"] = db.query(
        "SELECT code, title, action_kind, owner, due_on, status"
        " FROM biddesk_lessons WHERE review_id = ? ORDER BY due_on, code",
        (review["id"],),
    )
    estimate = int(review["opportunity_estimate_cents"])
    review["estimate_gap_cents"] = int(review["our_price_cents"]) - estimate
    return review


def reason_analysis(db: Database, outcome: str | None = None) -> list[Row]:
    """Counts and average price gaps by coded reason and outcome."""
    cleaned = v.require_choice(outcome, OUTCOMES, "outcome") if outcome else None
    rows = db.query(
        "SELECT outcome, primary_reason, COUNT(*) AS reviews,"
        " SUM(price_gap_cents) AS gap_cents_total,"
        " SUM(price_gap_bps) AS gap_bps_total,"
        " SUM(quality_score_bps) AS quality_total,"
        " SUM(price_score_bps) AS price_total"
        " FROM biddesk_reviews WHERE (? IS NULL OR outcome = ?)"
        " GROUP BY outcome, primary_reason ORDER BY outcome, reviews DESC",
        (cleaned, cleaned),
    )
    result: list[Row] = []
    for row in rows:
        count = int(row["reviews"])
        result.append(
            {
                "outcome": row["outcome"],
                "primary_reason": row["primary_reason"],
                "reviews": count,
                "average_price_gap_cents": round_div(int(row["gap_cents_total"]), count),
                "average_price_gap_bps": round_div(int(row["gap_bps_total"]), count),
                "average_quality_score_bps": round_div(int(row["quality_total"]), count),
                "average_price_score_bps": round_div(int(row["price_total"]), count),
            }
        )
    return result
