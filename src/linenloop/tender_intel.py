"""Competitor intelligence and win/loss analysis for tenders.

Intel is an observation with a confidence and a source, never a fact:
an estimated rival price at 30% confidence from a corridor conversation
must not read the same as one from a published award notice. Outcomes
close the loop -- every submitted tender that ends records our price,
the winning price, the margin we bid at, and reasons and lessons in
words. Win/loss analysis then aggregates what was recorded: win rate,
price gap on losses, margin on wins, and breakdowns by sector and by
winning competitor. Tenders closed without an outcome are counted and
named in the report, because silent gaps are how win rates lie.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import list_coded
from linenloop.tenders import get_tender
from linenloop.tenders_common import fetch_coded, margin_bps, new_coded

OUTCOMES = ("won", "lost", "withdrawn", "no_award")
_COMPETITOR_SELECT = "SELECT * FROM tender_competitors WHERE code = ?"


@mutation
def add_competitor(
    db: Database,
    actor: str,
    code: str,
    name: str,
    strengths: str = "",
    weaknesses: str = "",
    typical_discount_bps: int = 0,
) -> Row:
    code = new_coded(db, "tender_competitors", code, "competitor", "competitor code")
    cursor = db.execute(
        "INSERT INTO tender_competitors (code, name, strengths, weaknesses,"
        " typical_discount_bps, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.optional_text(strengths, "strengths", 1000),
            v.optional_text(weaknesses, "weaknesses", 1000),
            v.require_int(typical_discount_bps, "typical discount basis points", 0, 10000),
            utc_now(),
        ),
    )
    db.audit(actor, "competitor.add", "competitor", int(cursor.lastrowid or 0), {"code": code})
    return get_competitor(db, code)


def get_competitor(db: Database, code: str) -> Row:
    return fetch_coded(db, _COMPETITOR_SELECT, code, "competitor", "competitor code")


def list_competitors(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, ("active", "inactive"), "status")
    return list_coded(db, "tender_competitors", limit, ("status", status))


@mutation
def set_competitor_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, ("active", "inactive"), "status")
    competitor = get_competitor(db, code)
    if competitor["status"] == status:
        raise StateError(f"competitor {code} is already {status}")
    db.execute("UPDATE tender_competitors SET status = ? WHERE id = ?", (status, competitor["id"]))
    db.audit(
        actor,
        "competitor.status",
        "competitor",
        int(competitor["id"]),
        {"code": code, "to": status},
    )
    return get_competitor(db, code)


@mutation
def record_intel(
    db: Database,
    actor: str,
    tender_code: str,
    competitor_code: str,
    estimated_price_cents: int,
    confidence_bps: int = 5000,
    source: str = "",
    observed_on: str | None = None,
    note: str = "",
) -> Row:
    """Record one rival-price observation with its confidence."""
    tender = get_tender(db, tender_code)
    competitor = get_competitor(db, competitor_code)
    v.require_int(estimated_price_cents, "estimated price", minimum=0)
    v.require_int(confidence_bps, "confidence basis points", 0, 10000)
    day = v.parse_date(observed_on, "observed date") if observed_on else date.today()
    cursor = db.execute(
        "INSERT INTO tender_competitor_intel (tender_id, competitor_id,"
        " estimated_price_cents, confidence_bps, source, observed_on, note, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tender["id"],
            competitor["id"],
            estimated_price_cents,
            confidence_bps,
            v.optional_text(source, "source"),
            day.isoformat(),
            v.optional_text(note, "note", 1000),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "tender.intel",
        "tender",
        int(tender["id"]),
        {"code": tender_code, "competitor": competitor_code, "confidence_bps": confidence_bps},
    )
    return {
        "tender_code": tender_code,
        "competitor_code": competitor_code,
        "id": int(cursor.lastrowid or 0),
        "estimated_price_cents": estimated_price_cents,
        "confidence_bps": confidence_bps,
        "observed_on": day.isoformat(),
    }


def list_intel(db: Database, tender_code: str) -> list[Row]:
    tender = get_tender(db, tender_code)
    return db.query(
        "SELECT c.code AS competitor_code, c.name AS competitor_name,"
        " i.estimated_price_cents, i.confidence_bps, i.source, i.observed_on, i.note"
        " FROM tender_competitor_intel i JOIN tender_competitors c ON c.id = i.competitor_id"
        " WHERE i.tender_id = ? ORDER BY i.observed_on, c.code",
        (tender["id"],),
    )


def competitor_position(db: Database, tender_code: str, our_price_cents: int) -> list[Row]:
    """Our price against the latest intel per competitor, confidence shown.

    Only the most recent observation per competitor counts; averaging
    stale corridor talk with a fresh award notice invents precision.
    """
    v.require_int(our_price_cents, "our price", minimum=1)
    latest: dict[str, Row] = {}
    for row in list_intel(db, tender_code):  # ordered oldest first
        latest[str(row["competitor_code"])] = row
    position = []
    for code in sorted(latest):
        row = latest[code]
        rival = int(row["estimated_price_cents"])
        position.append(
            {
                "competitor_code": code,
                "estimated_price_cents": rival,
                "confidence_bps": row["confidence_bps"],
                "observed_on": row["observed_on"],
                "gap_cents": our_price_cents - rival,
                "gap_bps": (our_price_cents - rival) * 10000 // rival if rival else None,
                "cheaper_than_us": rival < our_price_cents,
            }
        )
    return position


@mutation
def record_outcome(
    db: Database,
    actor: str,
    tender_code: str,
    outcome: str,
    our_price_cents: int = 0,
    winning_price_cents: int = 0,
    winning_competitor_code: str | None = None,
    annual_cost_cents: int | None = None,
    reasons: str = "",
    lessons: str = "",
    decided_on: str | None = None,
) -> Row:
    """Close a submitted tender with the evidence win/loss needs."""
    outcome = v.require_choice(outcome, OUTCOMES, "outcome")
    tender = get_tender(db, tender_code)
    if tender["status"] not in ("submitted", "shortlisted"):
        raise StateError(
            f"tender {tender_code} is {tender['status']}; outcomes close submitted tenders"
        )
    if db.query_one("SELECT id FROM tender_outcomes WHERE tender_id = ?", (tender["id"],)):
        raise ConflictError(f"tender {tender_code} already has an outcome")
    v.require_int(our_price_cents, "our price", minimum=0)
    v.require_int(winning_price_cents, "winning price", minimum=0)
    winner_id = None
    if winning_competitor_code:
        winner_id = int(get_competitor(db, winning_competitor_code)["id"])
    if outcome == "lost" and winner_id is None and not reasons.strip():
        raise StateError("a loss needs the winning competitor or recorded reasons")
    margin = None
    if annual_cost_cents is not None and our_price_cents > 0:
        margin = margin_bps(our_price_cents, annual_cost_cents)
    day = v.parse_date(decided_on, "decided date") if decided_on else date.today()
    db.execute(
        "INSERT INTO tender_outcomes (tender_id, outcome, winning_competitor_id,"
        " our_price_cents, winning_price_cents, margin_bps, reasons, lessons,"
        " decided_on, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tender["id"],
            outcome,
            winner_id,
            our_price_cents,
            winning_price_cents,
            margin,
            v.optional_text(reasons, "reasons", 1000),
            v.optional_text(lessons, "lessons", 1000),
            day.isoformat(),
            actor,
            utc_now(),
        ),
    )
    new_status = {"won": "won", "lost": "lost"}.get(outcome, "withdrawn")
    db.execute(
        "UPDATE tender_opportunities SET status = ? WHERE id = ?", (new_status, tender["id"])
    )
    db.audit(
        actor,
        "tender.outcome",
        "tender",
        int(tender["id"]),
        {"code": tender_code, "outcome": outcome, "margin_bps": margin},
    )
    return get_outcome(db, tender_code)


def get_outcome(db: Database, tender_code: str) -> Row:
    tender = get_tender(db, tender_code)
    row = db.query_one(
        "SELECT o.*, c.code AS winning_competitor_code FROM tender_outcomes o"
        " LEFT JOIN tender_competitors c ON c.id = o.winning_competitor_id"
        " WHERE o.tender_id = ?",
        (tender["id"],),
    )
    if row is None:
        raise StateError(f"tender {tender_code} has no recorded outcome")
    return {"tender_code": tender_code, **row}


def _outcome_rows(db: Database, start: str, end: str) -> list[Row]:
    return db.query(
        "SELECT t.code, t.sector, o.outcome, o.our_price_cents, o.winning_price_cents,"
        " o.margin_bps, c.code AS winner FROM tender_outcomes o"
        " JOIN tender_opportunities t ON t.id = o.tender_id"
        " LEFT JOIN tender_competitors c ON c.id = o.winning_competitor_id"
        " WHERE o.decided_on BETWEEN ? AND ? ORDER BY o.decided_on, t.code",
        (start, end),
    )


def _group_stats(rows: list[Row], key: str) -> list[Row]:
    groups: dict[str, list[Row]] = {}
    for row in rows:
        groups.setdefault(str(row[key] or "unknown"), []).append(row)
    stats = []
    for name in sorted(groups):
        members = groups[name]
        decided = [r for r in members if r["outcome"] in ("won", "lost")]
        wins = sum(1 for r in members if r["outcome"] == "won")
        stats.append(
            {
                "group": name,
                "decided": len(decided),
                "won": wins,
                "win_rate_bps": wins * 10000 // len(decided) if decided else None,
            }
        )
    return stats


def win_loss_analysis(db: Database, period_start: str, period_end: str) -> Row:
    """Win rate, price gaps and margins over outcomes in the period."""
    start, end = v.parse_period(period_start, period_end)
    rows = _outcome_rows(db, start.isoformat(), end.isoformat())
    won = [r for r in rows if r["outcome"] == "won"]
    lost = [r for r in rows if r["outcome"] == "lost"]
    decided = len(won) + len(lost)
    gaps = [
        int(r["our_price_cents"]) - int(r["winning_price_cents"])
        for r in lost
        if r["winning_price_cents"]
    ]
    win_margins = [int(r["margin_bps"]) for r in won if r["margin_bps"] is not None]
    unrecorded = db.query(
        "SELECT code FROM tender_opportunities WHERE status IN ('won', 'lost')"
        " AND id NOT IN (SELECT tender_id FROM tender_outcomes) ORDER BY code"
    )
    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "outcomes": len(rows),
        "won": len(won),
        "lost": len(lost),
        "withdrawn": sum(1 for r in rows if r["outcome"] == "withdrawn"),
        "no_award": sum(1 for r in rows if r["outcome"] == "no_award"),
        "win_rate_bps": len(won) * 10000 // decided if decided else None,
        "won_value_cents": sum(int(r["our_price_cents"]) for r in won),
        "lost_value_cents": sum(int(r["our_price_cents"]) for r in lost),
        "average_loss_gap_cents": sum(gaps) // len(gaps) if gaps else None,
        "losses_priced_above_winner": sum(1 for gap in gaps if gap > 0),
        "average_win_margin_bps": sum(win_margins) // len(win_margins) if win_margins else None,
        "by_sector": _group_stats(rows, "sector"),
        "by_winning_competitor": _group_stats(lost, "winner"),
        "closed_without_outcome": [str(r["code"]) for r in unrecorded],
    }


def competitor_record(db: Database, competitor_code: str) -> Row:
    """One competitor's footprint: intel seen, tenders won against us."""
    competitor = get_competitor(db, competitor_code)
    intel = db.query_one(
        "SELECT COUNT(*) AS n, COUNT(DISTINCT tender_id) AS tenders"
        " FROM tender_competitor_intel WHERE competitor_id = ?",
        (competitor["id"],),
    )
    wins = db.query_one(
        "SELECT COUNT(*) AS n, COALESCE(SUM(winning_price_cents), 0) AS value"
        " FROM tender_outcomes WHERE winning_competitor_id = ? AND outcome = 'lost'",
        (competitor["id"],),
    )
    return {
        "competitor_code": competitor_code,
        "name": competitor["name"],
        "status": competitor["status"],
        "typical_discount_bps": competitor["typical_discount_bps"],
        "intel_observations": int(intel["n"]) if intel else 0,
        "tenders_observed": int(intel["tenders"]) if intel else 0,
        "times_beat_us": int(wins["n"]) if wins else 0,
        "value_won_from_us_cents": int(wins["value"]) if wins else 0,
    }


def intel_summary(db: Database) -> list[Row]:
    """Competitor intel across all tenders, freshest observation shown."""
    return db.query(
        "SELECT c.code AS competitor_code, c.name AS competitor_name,"
        " COUNT(*) AS observations, COUNT(DISTINCT i.tender_id) AS tenders,"
        " MAX(i.observed_on) AS latest_on,"
        " CAST(AVG(i.confidence_bps) AS INTEGER) AS average_confidence_bps"
        " FROM tender_competitor_intel i"
        " JOIN tender_competitors c ON c.id = i.competitor_id"
        " GROUP BY c.code, c.name ORDER BY observations DESC, c.code"
    )
