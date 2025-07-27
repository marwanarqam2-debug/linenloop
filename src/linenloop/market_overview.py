"""Market readiness digest: what needs an operator's eye today.

Counts the live pricing rules, auction lots still open past their
slot date, cleared lots awaiting settlement, and draft portfolio
snapshots, and states the latest finalised snapshot's margin and
utilisation. ``ready`` is false exactly when a lot is stranded --
open past its slot or cleared but unsettled -- so the CLI can use
the negative-answer exit without re-deriving the rule.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def market_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date").isoformat()
    open_past_slot = _count(
        db,
        "SELECT COUNT(*) AS n FROM market_auction_lots WHERE status = 'open' AND slot_date < ?",
        (day,),
    )
    cleared_unsettled = _count(
        db, "SELECT COUNT(*) AS n FROM market_auction_lots WHERE status = 'cleared'"
    )
    latest = db.query_one(
        "SELECT code, margin_bps, utilisation_bps FROM market_portfolio_snapshots"
        " WHERE status = 'finalised' ORDER BY as_of DESC, id DESC LIMIT 1"
    )
    return {
        "as_of": day,
        "active_rules": _count(
            db, "SELECT COUNT(*) AS n FROM market_price_rules WHERE status = 'active'"
        ),
        "draft_rules": _count(
            db, "SELECT COUNT(*) AS n FROM market_price_rules WHERE status = 'draft'"
        ),
        "open_lots": _count(
            db, "SELECT COUNT(*) AS n FROM market_auction_lots WHERE status = 'open'"
        ),
        "open_lots_past_slot": open_past_slot,
        "cleared_unsettled_lots": cleared_unsettled,
        "live_bids": _count(
            db, "SELECT COUNT(*) AS n FROM market_auction_bids WHERE status = 'submitted'"
        ),
        "draft_snapshots": _count(
            db,
            "SELECT COUNT(*) AS n FROM market_portfolio_snapshots WHERE status = 'draft'",
        ),
        "latest_snapshot_code": str(latest["code"]) if latest else "",
        "latest_margin_bps": int(latest["margin_bps"]) if latest else 0,
        "latest_utilisation_bps": int(latest["utilisation_bps"]) if latest else 0,
        "ready": open_past_slot == 0 and cleared_unsettled == 0,
    }
