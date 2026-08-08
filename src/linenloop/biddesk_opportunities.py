"""Opportunities pipeline: spotted to submitted, guarded.

An opportunity is one tender the desk might chase: buyer, sector,
estimated value in integer cents, contract length, deadline, owner
and incumbent. Stages run spotted, qualifying, scoring, writing,
review, submitted, then won or lost; no_bid and withdrawn are the
honest exits. The guards are the point. Writing demands a decided
bid (or conditional) scorecard, so nobody drafts answers for a
tender the desk never agreed to chase. Submitted is reached only
through an approved checklist, and won/lost only through a
win/loss review, so the pipeline can never claim an outcome nobody
analysed. Win probability is an explicit basis-point judgement,
restated at each move when the desk's view changes, and the
weighted value -- estimate times probability, rounded once -- is
what the forecast reports sum. Deadlines are explicit dates;
nothing here reads the clock.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.arithmetic import bps_amount, round_div
from linenloop.biddesk_common import (
    OPEN_STAGES,
    STAGES,
    party_code,
    require_bps,
    require_cents,
    require_count,
    require_date_order,
    sector,
    value_band,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "spotted": ("qualifying", "no_bid", "withdrawn"),
    "qualifying": ("scoring", "no_bid", "withdrawn"),
    "scoring": ("qualifying", "writing", "no_bid", "withdrawn"),
    "writing": ("review", "withdrawn"),
    "review": ("writing", "withdrawn"),
    "submitted": (),
    "won": (),
    "lost": (),
    "no_bid": (),
    "withdrawn": (),
}
_OPP_SELECT = "SELECT x.* FROM biddesk_opportunities x"


def _decorate(row: Row) -> Row:
    row["stage"] = row["status"]
    row["value_band"] = value_band(int(row["estimated_value_cents"]))
    row["weighted_value_cents"] = bps_amount(
        int(row["estimated_value_cents"]), int(row["win_probability_bps"])
    )
    row["monthly_value_cents"] = round_div(
        int(row["estimated_value_cents"]), int(row["contract_months"])
    )
    return row


@mutation
def add_opportunity(
    db: Database,
    actor: str,
    code: str,
    title: str,
    buyer: str,
    sector_name: str,
    estimated_value_cents: int,
    contract_months: int,
    deadline_on: str,
    discovered_on: str,
    owner: str,
    win_probability_bps: int,
    incumbent: str = "",
) -> Row:
    code = v.require_code(code, "opportunity code")
    deadline = v.parse_date(deadline_on, "deadline date")
    discovered = v.parse_date(discovered_on, "discovered date")
    require_date_order(discovered, deadline, "discovered date", "deadline date")
    create_coded(
        db,
        actor,
        "biddesk_opportunities",
        "biddesk_opportunity",
        "opportunity",
        {
            "code": code,
            "title": v.require_text(title, "opportunity title"),
            "buyer": party_code(buyer, "buyer code"),
            "sector": sector(sector_name),
            "estimated_value_cents": require_cents(
                estimated_value_cents, "estimated value cents", 1
            ),
            "contract_months": require_count(contract_months, "contract months", 1, 240),
            "deadline_on": deadline.isoformat(),
            "discovered_on": discovered.isoformat(),
            "owner": party_code(owner, "owner code"),
            "incumbent": party_code(incumbent, "incumbent code") if incumbent.strip() else "",
            "win_probability_bps": require_bps(win_probability_bps, "win probability bps"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_opportunity(db, code)


def get_opportunity(db: Database, code: str) -> Row:
    return _decorate(fetch_coded_row(db, _OPP_SELECT, code, "opportunity"))


def list_opportunities(
    db: Database,
    status: str | None = None,
    sector_name: str | None = None,
    owner: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, STAGES)
    sec = sector(sector_name) if sector_name else None
    own = party_code(owner, "owner code") if owner else None
    rows = list_select(
        db,
        _OPP_SELECT,
        "x.deadline_on, x.code",
        limit,
        ("x.status", cleaned),
        ("x.sector", sec),
        ("x.owner", own),
    )
    return [_decorate(row) for row in rows]


def opportunity_detail(db: Database, code: str, as_of: str = "") -> Row:
    """One opportunity with scorecards, checklists, usage and review."""
    opportunity = get_opportunity(db, code)
    if as_of:
        day = v.parse_date(as_of, "as of date")
        opportunity["days_to_deadline"] = (
            date.fromisoformat(str(opportunity["deadline_on"])) - day
        ).days
    opportunity["scorecards"] = db.query(
        "SELECT code, status, threshold_bps, total_score_bps, recommendation,"
        " decision, decided_by, decided_on FROM biddesk_scorecards"
        " WHERE opportunity_id = ? ORDER BY id",
        (opportunity["id"],),
    )
    opportunity["checklists"] = db.query(
        "SELECT code, version_no, status, deadline_on, approved_by,"
        " submitted_on, portal_ref FROM biddesk_checklists"
        " WHERE opportunity_id = ? ORDER BY version_no",
        (opportunity["id"],),
    )
    opportunity["library_usage"] = db.query(
        "SELECT ver.code AS version_code, b.code AS block_code, u.section,"
        " u.used_on FROM biddesk_block_usage u"
        " JOIN biddesk_block_versions ver ON ver.id = u.version_id"
        " JOIN biddesk_blocks b ON b.id = ver.block_id"
        " WHERE u.opportunity_id = ? ORDER BY u.used_on, u.id",
        (opportunity["id"],),
    )
    review = db.query_one(
        "SELECT code, outcome, primary_reason, price_gap_cents, price_gap_bps"
        " FROM biddesk_reviews WHERE opportunity_id = ?",
        (opportunity["id"],),
    )
    opportunity["review"] = review
    return opportunity


def _require_bid_decision(db: Database, opportunity: Row, code: str) -> None:
    decided = db.query_one(
        "SELECT COUNT(*) AS n FROM biddesk_scorecards WHERE opportunity_id = ?"
        " AND status = 'decided' AND decision IN ('bid', 'conditional')",
        (opportunity["id"],),
    )
    if not decided or int(decided["n"]) == 0:
        raise StateError(
            f"opportunity {code} has no decided bid scorecard; score and decide before writing"
        )


@mutation
def move_opportunity(
    db: Database,
    actor: str,
    code: str,
    stage: str,
    win_probability_bps: int | None = None,
) -> Row:
    """Move one stage, enforcing the desk's guards.

    Submitted, won and lost are refused here with directions:
    they belong to the checklist and the review respectively.
    """
    opportunity = get_opportunity(db, code)
    target = v.require_choice(stage, STAGES, "stage")
    if target == "submitted":
        raise StateError(f"opportunity {code} is submitted via its checklist, not directly")
    if target in ("won", "lost"):
        raise StateError(f"opportunity {code} outcome is recorded by a win/loss review")
    if target == "writing" and opportunity["status"] == "scoring":
        _require_bid_decision(db, opportunity, code)
    extra: dict[str, object] = {}
    if win_probability_bps is not None:
        extra["win_probability_bps"] = require_bps(win_probability_bps, "win probability bps")
    if target in ("no_bid", "withdrawn"):
        extra["win_probability_bps"] = 0
    move_status(
        db,
        actor,
        "biddesk_opportunities",
        "biddesk_opportunity",
        "opportunity",
        opportunity,
        target,
        _TRANSITIONS,
        extra=extra or None,
    )
    return get_opportunity(db, code)


def apply_outcome(
    db: Database,
    actor: str,
    opportunity: Row,
    outcome: str,
    on: str,
    our_price_cents: int,
    winning_price_cents: int,
) -> None:
    """Stamp a reviewed outcome; called by the review module only."""
    if opportunity["status"] not in ("submitted", "won", "lost"):
        raise StateError(
            f"opportunity {opportunity['code']} is {opportunity['status']};"
            " only a submitted bid can be won or lost"
        )
    db.execute(
        "UPDATE biddesk_opportunities SET status = ?, outcome_on = ?,"
        " our_price_cents = ?, winning_price_cents = ?,"
        " win_probability_bps = ? WHERE id = ?",
        (
            outcome,
            on,
            our_price_cents,
            winning_price_cents,
            10000 if outcome == "won" else 0,
            opportunity["id"],
        ),
    )
    db.audit(
        actor,
        "biddesk_opportunity.outcome",
        "biddesk_opportunity",
        int(opportunity["id"]),
        {"code": opportunity["code"], "outcome": outcome, "on": on},
    )


def open_opportunities(db: Database) -> list[Row]:
    marks = ", ".join("?" for _ in OPEN_STAGES)
    rows = db.query(
        f"SELECT * FROM biddesk_opportunities WHERE status IN ({marks})"  # noqa: S608
        " ORDER BY deadline_on, code",
        OPEN_STAGES,
    )
    return [_decorate(row) for row in rows]
