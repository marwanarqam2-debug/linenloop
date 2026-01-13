"""SPC readiness digest: what a quality manager asks each morning.

Counts live charts and their recent special-cause signals,
gauges whose calibration has lapsed (or never happened),
measurement studies that failed their verdict, capability
studies that are not capable, supplier audits and scorecards
still open, and nonconformances open or past due. ``ready`` is
false exactly when a gauge in service is out of calibration, an
NCR is past its due date, or a scorecard sits in draft -- the
three states that mean the quality system itself is behind, as
opposed to the process merely signalling, which is information
rather than unreadiness. Dates are explicit; nothing reads the
clock.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.records import sum_query
from linenloop.spc_gauges import calibration_due


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def spc_overview(db: Database, as_of: str, signal_window_days: int = 30) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(signal_window_days, "signal window days", 0, 3650)
    window_start = (day - timedelta(days=signal_window_days)).isoformat()
    due_rows = calibration_due(db, day.isoformat(), within_days=0)
    overdue_calibrations = sum(1 for row in due_rows if row["overdue"])
    overdue_ncrs = _count(
        db,
        "SELECT COUNT(*) AS n FROM spc_ncrs"
        " WHERE status IN ('open', 'containment', 'corrective')"
        " AND due_on <> '' AND due_on < ?",
        (day.isoformat(),),
    )
    draft_scorecards = _count(db, "SELECT COUNT(*) AS n FROM spc_scorecards WHERE status = 'draft'")
    return {
        "as_of": day.isoformat(),
        "active_charts": _count(db, "SELECT COUNT(*) AS n FROM spc_charts WHERE status = 'active'"),
        "baseline_charts": _count(
            db, "SELECT COUNT(*) AS n FROM spc_charts WHERE status = 'baseline'"
        ),
        "signals_in_window": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_signals s"
            " JOIN spc_subgroups g ON g.id = s.subgroup_id"
            " WHERE g.taken_on >= ? AND g.taken_on <= ?",
            (window_start, day.isoformat()),
        ),
        "active_gauges": _count(db, "SELECT COUNT(*) AS n FROM spc_gauges WHERE status = 'active'"),
        "quarantined_gauges": _count(
            db, "SELECT COUNT(*) AS n FROM spc_gauges WHERE status = 'quarantined'"
        ),
        "overdue_calibrations": overdue_calibrations,
        "msa_unacceptable": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_msa_studies WHERE verdict = 'unacceptable'",
        ),
        "bias_unacceptable": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_bias_studies WHERE verdict = 'unacceptable'",
        ),
        "capability_not_capable": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_capability_studies"
            " WHERE verdict = 'not_capable' AND status <> 'superseded'",
        ),
        "audits_open": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_supplier_audits"
            " WHERE status IN ('planned', 'conducted')",
        ),
        "draft_scorecards": draft_scorecards,
        "open_ncrs": _count(
            db,
            "SELECT COUNT(*) AS n FROM spc_ncrs"
            " WHERE status IN ('open', 'containment', 'corrective')",
        ),
        "overdue_ncrs": overdue_ncrs,
        "open_ncr_cost_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM spc_ncrs"
            " WHERE status IN ('open', 'containment', 'corrective')",
            (),
        ),
        "ready": overdue_calibrations == 0 and overdue_ncrs == 0 and draft_scorecards == 0,
    }
