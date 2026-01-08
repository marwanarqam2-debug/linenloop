"""Civic readiness digest: what an authority would ask about today.

Counts live frameworks and their headroom, active call-offs,
housing programmes with open voids and issued packs, lots still
in evaluation, service credits recorded but not yet credited or
waived, disclosure packs open and overdue at the explicit as-of
date, and the fullest budget year. ``ready`` is false exactly when
a disclosure is overdue or a KPI credit is still undecided, so the
CLI can use the negative-answer exit without re-deriving the rule.
Nothing reads the clock: overdue is judged against ``--as-of``.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.civic_common import ratio_bps
from linenloop.db import Database, Row
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def civic_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date").isoformat()
    ceiling = sum_query(
        db,
        "SELECT COALESCE(SUM(ceiling_cents), 0) AS total FROM civic_frameworks"
        " WHERE status = 'active'",
        (),
    )
    committed = sum_query(
        db,
        "SELECT COALESCE(SUM(committed_cents), 0) AS total FROM civic_frameworks"
        " WHERE status = 'active'",
        (),
    )
    overdue = _count(
        db,
        "SELECT COUNT(*) AS n FROM civic_disclosures"
        " WHERE status IN ('received', 'gathering', 'review') AND due_on < ?",
        (day,),
    )
    undecided_credits = _count(
        db,
        "SELECT COUNT(*) AS n FROM civic_kpi_periods"
        " WHERE status = 'recorded' AND credit_cents > 0",
    )
    budget = db.query_one(
        "SELECT code, budget_cents, committed_cents, spent_cents"
        " FROM civic_budget_years WHERE status = 'active'"
        " ORDER BY MAX(committed_cents, spent_cents) DESC, code LIMIT 1"
    )
    forecast = max(int(budget["committed_cents"]), int(budget["spent_cents"])) if budget else 0
    return {
        "as_of": day,
        "active_frameworks": _count(
            db, "SELECT COUNT(*) AS n FROM civic_frameworks WHERE status = 'active'"
        ),
        "framework_ceiling_cents": ceiling,
        "framework_committed_cents": committed,
        "framework_headroom_cents": ceiling - committed,
        "framework_utilisation_bps": ratio_bps(committed, ceiling),
        "active_calloffs": _count(
            db, "SELECT COUNT(*) AS n FROM civic_calloffs WHERE status = 'active'"
        ),
        "calloff_delivered_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(delivered_cents), 0) AS total FROM civic_calloffs"
            " WHERE status IN ('active', 'completed')",
            (),
        ),
        "active_programmes": _count(
            db,
            "SELECT COUNT(*) AS n FROM civic_housing_programmes WHERE status = 'active'",
        ),
        "open_voids": _count(
            db,
            "SELECT COUNT(*) AS n FROM civic_voids"
            " WHERE status IN ('notified', 'in_progress', 'ready')",
        ),
        "issued_packs": _count(
            db, "SELECT COUNT(*) AS n FROM civic_tenancy_packs WHERE status = 'issued'"
        ),
        "housing_charged_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(charged_cents), 0) AS total FROM civic_housing_programmes"
            " WHERE status IN ('active', 'completed')",
            (),
        ),
        "open_lots": _count(
            db, "SELECT COUNT(*) AS n FROM civic_lots WHERE status IN ('open', 'evaluating')"
        ),
        "awarded_lots": _count(db, "SELECT COUNT(*) AS n FROM civic_lots WHERE status = 'awarded'"),
        "awarded_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(awarded_cents), 0) AS total FROM civic_lots"
            " WHERE status = 'awarded'",
            (),
        ),
        "undecided_credits": undecided_credits,
        "undecided_credit_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(credit_cents), 0) AS total FROM civic_kpi_periods"
            " WHERE status = 'recorded' AND credit_cents > 0",
            (),
        ),
        "open_disclosures": _count(
            db,
            "SELECT COUNT(*) AS n FROM civic_disclosures"
            " WHERE status IN ('received', 'gathering', 'review')",
        ),
        "overdue_disclosures": overdue,
        "fullest_budget_code": str(budget["code"]) if budget else "",
        "fullest_budget_utilisation_bps": ratio_bps(
            forecast, int(budget["budget_cents"]) if budget else 0
        ),
        "ready": overdue == 0 and undecided_credits == 0,
    }
