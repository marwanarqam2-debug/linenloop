"""Competitor records: who the rivals are and how they have fared.

Split out of :mod:`linenloop.tender_intel` (round CA), which keeps
intel observations, outcomes and win/loss analysis. A competitor is a
standing record those observations point at, so it sits below them:
tender_intel imports get_competitor from here and re-exports the
public names, keeping existing import paths unchanged.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.records import insert_coded, list_coded
from linenloop.tenders_common import fetch_coded, new_coded

__all__ = [
    "add_competitor",
    "competitor_record",
    "get_competitor",
    "list_competitors",
    "set_competitor_status",
]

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
    insert_coded(
        db,
        actor,
        "tender_competitors",
        "competitor",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "strengths": v.optional_text(strengths, "strengths", 1000),
            "weaknesses": v.optional_text(weaknesses, "weaknesses", 1000),
            "typical_discount_bps": v.require_int(
                typical_discount_bps, "typical discount basis points", 0, 10000
            ),
            "created_at": utc_now(),
        },
        None,
        action="competitor.add",
    )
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
