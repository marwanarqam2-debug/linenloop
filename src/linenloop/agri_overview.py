"""Agri readiness digest: the season at a glance.

Counts live holdings and sites, active cohorts and their
headcount, garments still outstanding and lost charges awaiting a
write-off, hygiene programmes and audits stuck in corrective
action, harvest plans and their uncovered shortfall, soil charges
awaiting a decision, and accommodation beds and charges. ``ready``
is false exactly when a failed audit still awaits corrective
close or a draft peak plan was never approved, so the CLI can use
the negative-answer exit without re-deriving the rule.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import ratio_bps
from linenloop.db import Database, Row
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def agri_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date").isoformat()
    corrective = _count(
        db, "SELECT COUNT(*) AS n FROM agri_hygiene_audits WHERE status = 'corrective'"
    )
    draft_plans = _count(db, "SELECT COUNT(*) AS n FROM agri_peak_plans WHERE status = 'draft'")
    active_beds = sum_query(
        db,
        "SELECT COALESCE(SUM(beds), 0) AS total FROM agri_accommodation_blocks"
        " WHERE status = 'active'",
        (),
    )
    occupied = sum_query(
        db,
        "SELECT COALESCE(SUM(occupied_beds), 0) AS total FROM agri_accommodation_weeks w"
        " JOIN agri_accommodation_blocks b ON b.id = w.block_id"
        " WHERE b.status = 'active' AND w.week_start <= ?"
        " AND w.week_start = (SELECT MAX(w2.week_start) FROM agri_accommodation_weeks w2"
        "  WHERE w2.block_id = b.id AND w2.week_start <= ?)",
        (day, day),
    )
    return {
        "as_of": day,
        "active_holdings": _count(
            db, "SELECT COUNT(*) AS n FROM agri_holdings WHERE status = 'active'"
        ),
        "active_sites": _count(db, "SELECT COUNT(*) AS n FROM agri_sites WHERE status = 'active'"),
        "active_cohorts": _count(
            db,
            "SELECT COUNT(*) AS n FROM agri_cohorts WHERE status = 'active'"
            " AND starts_on <= ? AND ends_on >= ?",
            (day, day),
        ),
        "active_headcount": sum_query(
            db,
            "SELECT COALESCE(SUM(headcount), 0) AS total FROM agri_cohorts"
            " WHERE status = 'active' AND starts_on <= ? AND ends_on >= ?",
            (day, day),
        ),
        "outstanding_garments": sum_query(
            db,
            "SELECT COALESCE(SUM(quantity - returned_quantity - lost_quantity), 0)"
            " AS total FROM agri_garment_issues WHERE status <> 'closed'",
            (),
        ),
        "lost_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(lost_charge_cents), 0) AS total"
            " FROM agri_garment_issues WHERE status <> 'closed'",
            (),
        ),
        "active_programmes": _count(
            db,
            "SELECT COUNT(*) AS n FROM agri_hygiene_programmes WHERE status = 'active'"
            " AND starts_on <= ? AND ends_on >= ?",
            (day, day),
        ),
        "corrective_audits": corrective,
        "live_peak_plans": _count(
            db,
            "SELECT COUNT(*) AS n FROM agri_peak_plans WHERE status IN ('approved', 'active')",
        ),
        "peak_shortfall_pieces": sum_query(
            db,
            "SELECT COALESCE(SUM(shortfall_pieces), 0) AS total FROM agri_peak_plans"
            " WHERE status IN ('approved', 'active')",
            (),
        ),
        "draft_peak_plans": draft_plans,
        "assessed_soil_charges": _count(
            db, "SELECT COUNT(*) AS n FROM agri_soil_charges WHERE status = 'assessed'"
        ),
        "assessed_soil_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(total_cents), 0) AS total FROM agri_soil_charges"
            " WHERE status = 'assessed'",
            (),
        ),
        "active_beds": active_beds,
        "latest_occupied_beds": occupied,
        "bed_occupancy_bps": ratio_bps(occupied, active_beds),
        "accommodation_charge_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(charge_cents), 0) AS total"
            " FROM agri_accommodation_blocks WHERE status IN ('active', 'closed')",
            (),
        ),
        "ready": corrective == 0 and draft_plans == 0,
    }
