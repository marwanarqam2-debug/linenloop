"""Warehouse readiness digest: what a data platform owner asks daily.

Counts active targets and jobs, recent run outcomes and rows
shipped, active jobs that have never succeeded (a pipeline that
exists only on paper), certified metrics and how many are stale,
and contracts with open breaches. ``ready`` is false exactly
when a breach is open, a run failed inside the window, or an
active job has never shipped -- states that mean downstream
consumers are reading stale or broken data, as opposed to drafts
and uncertified metrics, which are merely unfinished. Dates are
explicit; nothing reads the clock.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.records import sum_query
from linenloop.warehouse_usage import stale_metrics


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def warehouse_overview(db: Database, as_of: str, window_days: int = 30) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    window_start = (day - timedelta(days=window_days)).isoformat()
    failed_in_window = _count(
        db,
        "SELECT COUNT(*) AS n FROM warehouse_runs"
        " WHERE status = 'failed' AND finished_on >= ? AND finished_on <= ?",
        (window_start, day.isoformat()),
    )
    never_succeeded = _count(
        db,
        "SELECT COUNT(*) AS n FROM warehouse_jobs j WHERE j.status = 'active'"
        " AND NOT EXISTS (SELECT 1 FROM warehouse_runs r"
        "  WHERE r.job_id = j.id AND r.status = 'succeeded')",
    )
    open_breaches = _count(
        db,
        "SELECT COUNT(*) AS n FROM warehouse_breaches WHERE status IN ('open', 'acknowledged')",
    )
    return {
        "as_of": day.isoformat(),
        "active_targets": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_targets WHERE status = 'active'"
        ),
        "paused_targets": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_targets WHERE status = 'paused'"
        ),
        "active_jobs": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_jobs WHERE status = 'active'"
        ),
        "draft_jobs": _count(db, "SELECT COUNT(*) AS n FROM warehouse_jobs WHERE status = 'draft'"),
        "runs_in_window": _count(
            db,
            "SELECT COUNT(*) AS n FROM warehouse_runs WHERE finished_on >= ? AND finished_on <= ?",
            (window_start, day.isoformat()),
        ),
        "failed_runs_in_window": failed_in_window,
        "rows_shipped_in_window": sum_query(
            db,
            "SELECT COALESCE(SUM(row_count), 0) AS total FROM warehouse_runs"
            " WHERE status = 'succeeded' AND finished_on >= ? AND finished_on <= ?",
            (window_start, day.isoformat()),
        ),
        "active_jobs_never_succeeded": never_succeeded,
        "certified_metrics": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_metrics WHERE status = 'certified'"
        ),
        "draft_metrics": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_metrics WHERE status = 'draft'"
        ),
        "stale_certified_metrics": len(stale_metrics(db, day.isoformat(), window_days)),
        "active_dimensions": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_dimensions WHERE status = 'active'"
        ),
        "active_contracts": _count(
            db, "SELECT COUNT(*) AS n FROM warehouse_contracts WHERE status = 'active'"
        ),
        "open_breaches": open_breaches,
        "ready": open_breaches == 0 and failed_in_window == 0 and never_succeeded == 0,
    }
