"""Capital readiness digest: what a lender would ask about today.

Counts live cover, open claims, funded factoring, drawn facilities
and -- the number that decides readiness -- covenant breaches
still recorded without a waiver, plus draft packs never
finalised. ``ready`` is false exactly when an unwaived breach or
a stranded draft pack exists, so the CLI can use the
negative-answer exit without re-deriving the rule.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.capital_common import ratio_bps
from linenloop.db import Database, Row
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def capital_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date").isoformat()
    unwaived = _count(
        db,
        "SELECT COUNT(*) AS n FROM capital_covenant_tests"
        " WHERE result = 'fail' AND status = 'recorded'",
    )
    draft_packs = _count(db, "SELECT COUNT(*) AS n FROM capital_packs WHERE status = 'draft'")
    drawn = sum_query(
        db,
        "SELECT COALESCE(SUM(drawn_cents), 0) AS total FROM capital_facilities"
        " WHERE status = 'active'",
        (),
    )
    limit_total = sum_query(
        db,
        "SELECT COALESCE(SUM(limit_cents), 0) AS total FROM capital_facilities"
        " WHERE status = 'active'",
        (),
    )
    latest = db.query_one(
        "SELECT code, revenue_cents, receivables_cents, concentration_bps"
        " FROM capital_packs WHERE status = 'finalised'"
        " ORDER BY period_end DESC, id DESC LIMIT 1"
    )
    return {
        "as_of": day,
        "active_policies": _count(
            db, "SELECT COUNT(*) AS n FROM capital_policies WHERE status = 'active'"
        ),
        "insured_limit_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(l.limit_cents), 0) AS total FROM capital_insured_limits l"
            " JOIN capital_policies p ON p.id = l.policy_id"
            " WHERE l.status = 'active' AND p.status = 'active'"
            " AND l.approved_on <= ? AND l.expires_on >= ?"
            " AND p.starts_on <= ? AND p.ends_on >= ?",
            (day, day, day, day),
        ),
        "open_claims": _count(
            db,
            "SELECT COUNT(*) AS n FROM capital_claims"
            " WHERE status IN ('notified', 'assessed', 'approved')",
        ),
        "open_claims_covered_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(covered_cents), 0) AS total FROM capital_claims"
            " WHERE status IN ('notified', 'assessed', 'approved')",
            (),
        ),
        "funded_batches": _count(
            db, "SELECT COUNT(*) AS n FROM capital_factor_batches WHERE status = 'funded'"
        ),
        "funded_advance_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(advance_cents), 0) AS total FROM capital_factor_batches"
            " WHERE status = 'funded'",
            (),
        ),
        "active_facilities": _count(
            db, "SELECT COUNT(*) AS n FROM capital_facilities WHERE status = 'active'"
        ),
        "drawn_cents": drawn,
        "facility_limit_cents": limit_total,
        "facility_utilisation_bps": ratio_bps(drawn, limit_total),
        "unwaived_breaches": unwaived,
        "draft_packs": draft_packs,
        "latest_pack_code": str(latest["code"]) if latest else "",
        "latest_revenue_cents": int(latest["revenue_cents"]) if latest else 0,
        "latest_receivables_cents": int(latest["receivables_cents"]) if latest else 0,
        "latest_concentration_bps": int(latest["concentration_bps"]) if latest else 0,
        "ready": unwaived == 0 and draft_packs == 0,
    }
