"""Bid-desk readiness digest: what the desk owner asks daily.

Counts the library (approved blocks, expired or expiring inside
the window), the pipeline (open bids, weighted value, deadline
risks), decisions waiting (scored cards nobody signed, checklists
in progress), and learning debt (open and overdue lessons).
``ready`` is false exactly when something can hurt a live bid or
has already been forgotten: an approved block past expiry, a
deadline risk inside the window, a failed checklist, or an
overdue lesson. Drafts are merely unfinished. Dates are explicit.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.biddesk_blocks import expiring_blocks
from linenloop.biddesk_lessons import overdue_lessons
from linenloop.biddesk_reports import deadline_risk, forecast
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def biddesk_overview(db: Database, as_of: str, window_days: int = 30) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    expiring = expiring_blocks(db, as_of, window_days)
    expired = [row for row in expiring if row["expired"]]
    risks = deadline_risk(db, as_of, window_days)
    overdue = overdue_lessons(db, as_of)
    failed = _count(db, "SELECT COUNT(*) AS n FROM biddesk_checklists WHERE status = 'failed'")
    digest = forecast(db, as_of)
    return {
        "as_of": day.isoformat(),
        "window_days": window_days,
        "approved_blocks": _count(
            db, "SELECT COUNT(*) AS n FROM biddesk_blocks WHERE status = 'approved'"
        ),
        "draft_blocks": _count(
            db, "SELECT COUNT(*) AS n FROM biddesk_blocks WHERE status = 'draft'"
        ),
        "expired_blocks": len(expired),
        "expiring_blocks": len(expiring),
        "open_opportunities": digest["open_opportunities"],
        "weighted_pipeline_cents": digest["weighted_pipeline_cents"],
        "win_rate_bps": digest["win_rate_bps"],
        "decided": digest["decided"],
        "deadline_risks": len(risks),
        "scored_awaiting_decision": _count(
            db, "SELECT COUNT(*) AS n FROM biddesk_scorecards WHERE status = 'scored'"
        ),
        "checklists_in_progress": _count(
            db,
            "SELECT COUNT(*) AS n FROM biddesk_checklists WHERE status IN ('draft', 'in_progress')",
        ),
        "failed_checklists": failed,
        "open_lessons": _count(
            db,
            "SELECT COUNT(*) AS n FROM biddesk_lessons WHERE status IN ('open', 'in_progress')",
        ),
        "overdue_lessons": len(overdue),
        "ready": not expired and not risks and failed == 0 and not overdue,
    }
