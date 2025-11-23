"""Depot readiness digest: what the depot operator asks today.

Counts live depots and shift headcount, open uniform issues and
the loss still outstanding on them, cold programmes whose
inspection is overdue at the as-of date, agency kits out and
balances still owing, welfare services whose latest count came up
short, confirmed peak plans whose peak week outruns kit stock,
and draft charge runs never finalised. ``ready`` is false exactly
when an inspection is overdue, a balance is owing, a towel count
is short, a peak plan is short of kits or a charge run sits in
draft, so the CLI can use the negative-answer exit without
re-deriving the rule. Historical rotation breaches are reported,
not held against readiness: the shift already happened.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.records import sum_query


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def depot_overview(db: Database, as_of: str) -> Row:
    day = v.parse_date(as_of, "as of date").isoformat()
    overdue = _count(
        db,
        "SELECT COUNT(*) AS n FROM depot_cold_programmes p WHERE p.status = 'active'"
        " AND COALESCE((SELECT MAX(i.next_due_on) FROM depot_cold_inspections i"
        "  WHERE i.programme_id = p.id), '') < ?",
        (day,),
    )
    balance = sum_query(
        db,
        "SELECT COALESCE(SUM(net_balance_cents), 0) AS total FROM depot_agency_issues"
        " WHERE status = 'returned'",
        (),
    )
    towel_short = _count(
        db,
        "SELECT COUNT(*) AS n FROM depot_welfare_services s WHERE s.status = 'active'"
        " AND COALESCE((SELECT c.missing_count FROM depot_welfare_counts c"
        "  WHERE c.service_id = s.id ORDER BY c.counted_on DESC, c.id DESC LIMIT 1), 0) > 0",
    )
    peak_short = _count(
        db,
        "SELECT COUNT(*) AS n FROM depot_peak_plans p"
        " JOIN depot_agency_kits k ON k.id = p.kit_id"
        " WHERE p.status = 'confirmed' AND p.peak_workers > k.stock_count",
    )
    draft_runs = _count(db, "SELECT COUNT(*) AS n FROM depot_charge_runs WHERE status = 'draft'")
    return {
        "as_of": day,
        "active_depots": _count(
            db, "SELECT COUNT(*) AS n FROM depot_sites WHERE status = 'active'"
        ),
        "shift_headcount": sum_query(
            db,
            "SELECT COALESCE(SUM(headcount), 0) AS total FROM depot_shift_patterns"
            " WHERE status = 'active'",
            (),
        ),
        "open_uniform_issues": _count(
            db,
            "SELECT COUNT(*) AS n FROM depot_uniform_issues"
            " WHERE status IN ('issued', 'part_returned')",
        ),
        "uniform_loss_outstanding_cents": sum_query(
            db,
            "SELECT COALESCE(SUM(net_loss_cents), 0) AS total FROM depot_uniform_issues"
            " WHERE status <> 'closed'",
            (),
        ),
        "active_cold_programmes": _count(
            db, "SELECT COUNT(*) AS n FROM depot_cold_programmes WHERE status = 'active'"
        ),
        "inspections_overdue": overdue,
        "rotation_breaches": _count(
            db, "SELECT COUNT(*) AS n FROM depot_cold_rotations WHERE result = 'breach'"
        ),
        "agency_kits_out": _count(
            db, "SELECT COUNT(*) AS n FROM depot_agency_issues WHERE status = 'issued'"
        ),
        "agency_balance_cents": balance,
        "towel_services_short": towel_short,
        "confirmed_peak_plans": _count(
            db, "SELECT COUNT(*) AS n FROM depot_peak_plans WHERE status = 'confirmed'"
        ),
        "peak_plans_short_kits": peak_short,
        "draft_charge_runs": draft_runs,
        "ready": overdue == 0
        and balance == 0
        and towel_short == 0
        and peak_short == 0
        and draft_runs == 0,
    }
