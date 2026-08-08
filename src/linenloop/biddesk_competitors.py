"""Competitor intelligence: who else wants the work, and at what price.

A competitor record is the desk's standing picture of a rival --
sector focus, typical discount, strengths and weaknesses -- while
intelligence observations are the dated evidence underneath it:
a price seen on a framework, a capacity rumour, an incumbency
fact, each with a source and a confidence in basis points so a
guess never masquerades as a fact. Observations may bind to an
opportunity, and then the competitor's focus must cover that
opportunity's sector and the observed price is read against the
estimate as an exact basis-point gap. The profile report joins
the other direction: how often this rival actually beat us in
reviewed losses, and the average price gap when they did, so the
next scorecard's competition criterion cites history, not vibes.
Retiring a competitor refuses while open opportunities name them
as incumbent -- the live picture must stay explainable.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import round_div
from linenloop.biddesk_common import (
    insert_child_row,
    price_gap,
    require_bps,
    require_cents,
    sector,
)
from linenloop.biddesk_opportunities import get_opportunity
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

COMPETITOR_STATUSES = ("active", "watch", "retired")
INTEL_KINDS = ("pricing", "capability", "relationship", "capacity", "incumbency")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("watch", "retired"),
    "watch": ("active", "retired"),
    "retired": ("watch",),
}
_COMP_SELECT = "SELECT x.* FROM biddesk_competitors x"
_INTEL_SELECT = (
    "SELECT i.*, c.code AS competitor_code, o.code AS opportunity_code,"
    " o.estimated_value_cents AS opportunity_estimate_cents"
    " FROM biddesk_competitor_intel i"
    " JOIN biddesk_competitors c ON c.id = i.competitor_id"
    " LEFT JOIN biddesk_opportunities o ON o.id = i.opportunity_id"
)


@mutation
def add_competitor(
    db: Database,
    actor: str,
    code: str,
    name: str,
    sector_focus: str = "all",
    typical_discount_bps: int = 0,
    strengths: str = "",
    weaknesses: str = "",
) -> Row:
    code = v.require_code(code, "competitor code")
    create_coded(
        db,
        actor,
        "biddesk_competitors",
        "biddesk_competitor",
        "competitor",
        {
            "code": code,
            "name": v.require_text(name, "competitor name"),
            "sector_focus": sector(sector_focus, allow_all=True),
            "typical_discount_bps": require_bps(typical_discount_bps, "typical discount bps"),
            "strengths": v.optional_text(strengths, "strengths", 500),
            "weaknesses": v.optional_text(weaknesses, "weaknesses", 500),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_competitor(db, code)


def get_competitor(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COMP_SELECT, code, "competitor")


def list_competitors(
    db: Database, status: str | None = None, sector_focus: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, COMPETITOR_STATUSES)
    focus = sector(sector_focus, allow_all=True) if sector_focus else None
    return list_select(
        db, _COMP_SELECT, "x.code", limit, ("x.status", cleaned), ("x.sector_focus", focus)
    )


@mutation
def set_competitor_status(db: Database, actor: str, code: str, status: str) -> Row:
    competitor = get_competitor(db, code)
    if status.strip().lower() == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM biddesk_opportunities WHERE incumbent = ?"
            " AND status IN ('spotted', 'qualifying', 'scoring', 'writing', 'review')",
            (code,),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"competitor {code} is incumbent on {live['n']} open"
                " opportunity(ies); retire them first"
            )
    move_status(
        db,
        actor,
        "biddesk_competitors",
        "biddesk_competitor",
        "competitor",
        competitor,
        status,
        _TRANSITIONS,
    )
    return get_competitor(db, code)


def _decorate_intel(row: Row) -> Row:
    estimate = row.get("opportunity_estimate_cents")
    observed = int(row["estimated_price_cents"])
    if estimate and observed:
        gap, gap_bps = price_gap(observed, int(estimate))
        row["gap_to_estimate_cents"] = gap
        row["gap_to_estimate_bps"] = gap_bps
    else:
        row["gap_to_estimate_cents"] = 0
        row["gap_to_estimate_bps"] = 0
    return row


@mutation
def add_intel(
    db: Database,
    actor: str,
    competitor_code: str,
    observed_on: str,
    kind: str,
    confidence_bps: int,
    source: str,
    opportunity_code: str = "",
    estimated_price_cents: int = 0,
    note: str = "",
) -> Row:
    competitor = get_competitor(db, competitor_code)
    if competitor["status"] == "retired":
        raise StateError(f"competitor {competitor_code} is retired; reinstate to watch first")
    day = v.parse_date(observed_on, "observed date")
    cleaned_kind = v.require_choice(kind, INTEL_KINDS, "intel kind")
    price = require_cents(estimated_price_cents, "estimated price cents", 0)
    if cleaned_kind == "pricing" and price <= 0:
        raise ValidationError("pricing intelligence must carry an estimated price")
    if cleaned_kind != "pricing" and price:
        raise ValidationError("only pricing intelligence carries an estimated price")
    opportunity_id: int | None = None
    if opportunity_code.strip():
        opportunity = get_opportunity(db, opportunity_code)
        focus = str(competitor["sector_focus"])
        if focus not in ("all", str(opportunity["sector"])):
            raise ConflictError(
                f"competitor {competitor_code} focuses on {focus}, not {opportunity['sector']}"
            )
        opportunity_id = int(opportunity["id"])
    row_id = insert_child_row(
        db,
        "biddesk_competitor_intel",
        {
            "competitor_id": competitor["id"],
            "opportunity_id": opportunity_id,
            "observed_on": day.isoformat(),
            "kind": cleaned_kind,
            "estimated_price_cents": price,
            "confidence_bps": require_bps(confidence_bps, "confidence bps"),
            "source": v.require_text(source, "source", 200),
            "note": v.optional_text(note, "note", 500),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    audit_row(
        db,
        actor,
        "biddesk_competitor_intel.record",
        "biddesk_competitor",
        int(competitor["id"]),
        {"competitor": competitor_code, "kind": cleaned_kind, "on": day.isoformat()},
    )
    row = db.query_one(_INTEL_SELECT + " WHERE i.id = ?", (row_id,))
    if row is None:  # pragma: no cover - just inserted
        raise StateError("intel row vanished after insert")
    return _decorate_intel(row)


def list_intel(
    db: Database,
    competitor_code: str | None = None,
    opportunity_code: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    competitor = v.require_code(competitor_code, "competitor code") if competitor_code else None
    opportunity = v.require_code(opportunity_code, "opportunity code") if opportunity_code else None
    cleaned_kind = v.require_choice(kind, INTEL_KINDS, "intel kind") if kind else None
    rows = db.query(
        _INTEL_SELECT + " WHERE (? IS NULL OR c.code = ?) AND (? IS NULL OR o.code = ?)"
        " AND (? IS NULL OR i.kind = ?) ORDER BY i.observed_on DESC, i.id DESC LIMIT ?",
        (competitor, competitor, opportunity, opportunity, cleaned_kind, cleaned_kind, limit),
    )
    return [_decorate_intel(row) for row in rows]


def competitor_profile(db: Database, code: str) -> Row:
    """Standing picture plus reviewed head-to-head history."""
    competitor = get_competitor(db, code)
    intel = list_intel(db, competitor_code=code, limit=10000)
    competitor["intel_count"] = len(intel)
    competitor["pricing_observations"] = sum(1 for row in intel if row["kind"] == "pricing")
    competitor["average_confidence_bps"] = (
        round_div(sum(int(row["confidence_bps"]) for row in intel), len(intel)) if intel else 0
    )
    losses = db.query(
        "SELECT price_gap_cents, price_gap_bps FROM biddesk_reviews"
        " WHERE winning_competitor_id = ? AND outcome = 'lost'",
        (competitor["id"],),
    )
    competitor["wins_against_us"] = len(losses)
    competitor["average_price_gap_bps"] = (
        round_div(sum(int(row["price_gap_bps"]) for row in losses), len(losses)) if losses else 0
    )
    incumbent = db.query_one(
        "SELECT COUNT(*) AS n FROM biddesk_opportunities WHERE incumbent = ?"
        " AND status IN ('spotted', 'qualifying', 'scoring', 'writing', 'review')",
        (code,),
    )
    competitor["incumbent_open_opportunities"] = int(incumbent["n"]) if incumbent else 0
    competitor["recent_intel"] = intel[:10]
    return competitor
