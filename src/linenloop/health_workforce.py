"""Doctor checks for workforce: persisted decisions stay coherent.

The invariants are the ones the domain modules enforce on write --
levels on the five-point scale, awards within headcount, payroll
arithmetic that sums, exports that carry their hash, cover that is
never the absent person. An open shift whose start has passed with
bids still pending is a warning, not a failure: someone must award
or cancel it, but nothing is corrupt yet.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def workforce_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "staff_skills" in table_set:
        count_check(
            db,
            checks,
            "staff_skills_level_range",
            "SELECT COUNT(*) AS n FROM staff_skills WHERE level NOT BETWEEN 1 AND 5"
            " OR (expires_on IS NOT NULL AND expires_on <= assessed_on)",
            "every skill assessment is level 1-5 and expires after it was assessed",
            "{n} skill assessment(s) outside level 1-5 or expiring before assessment",
        )
    if "skill_requirements" in table_set:
        count_check(
            db,
            checks,
            "skill_requirements_bounds",
            "SELECT COUNT(*) AS n FROM skill_requirements"
            " WHERE min_level NOT BETWEEN 1 AND 5 OR min_holders < 1"
            " OR (effective_to IS NOT NULL AND effective_to < effective_from)",
            "every skill requirement has a level, holders and a sane window",
            "{n} skill requirement(s) with impossible bounds",
        )
    if "open_shifts" in table_set:
        count_check(
            db,
            checks,
            "open_shifts_shape",
            "SELECT COUNT(*) AS n FROM open_shifts WHERE headcount < 1"
            " OR ends_at <= starts_at OR min_level NOT BETWEEN 1 AND 5",
            "every open shift has headcount, a positive span and a level",
            "{n} open shift(s) with impossible shape",
        )
        count_check(
            db,
            checks,
            "open_shifts_over_awarded",
            "SELECT COUNT(*) AS n FROM open_shifts o WHERE"
            " (SELECT COUNT(*) FROM shift_awards a WHERE a.open_shift_id = o.id) > o.headcount",
            "no open shift is awarded beyond its headcount",
            "{n} open shift(s) awarded beyond headcount",
        )
        count_check(
            db,
            checks,
            "open_shifts_stale_pending",
            "SELECT COUNT(*) AS n FROM open_shifts o WHERE o.status = 'open'"
            " AND o.starts_at < datetime('now')"
            " AND EXISTS (SELECT 1 FROM shift_bids b WHERE b.open_shift_id = o.id"
            " AND b.status = 'pending')",
            "no past open shift still has pending bids",
            "{n} past open shift(s) still have pending bids; award or cancel them",
            status="warn",
        )
    if "shift_bids" in table_set:
        count_check(
            db,
            checks,
            "shift_bids_awarded_without_award",
            "SELECT COUNT(*) AS n FROM shift_bids b WHERE b.status = 'awarded'"
            " AND NOT EXISTS (SELECT 1 FROM shift_awards a WHERE a.bid_id = b.id)",
            "every awarded bid has an award record",
            "{n} awarded bid(s) without an award record",
        )
        count_check(
            db,
            checks,
            "shift_bids_preference_range",
            "SELECT COUNT(*) AS n FROM shift_bids WHERE preference_rank NOT BETWEEN 1 AND 100",
            "every bid preference rank is 1-100",
            "{n} bid(s) with a preference rank outside 1-100",
        )
    if "overtime_allocations" in table_set:
        count_check(
            db,
            checks,
            "overtime_allocations_arithmetic",
            "SELECT COUNT(*) AS n FROM overtime_allocations"
            " WHERE total_cents != base_cents + premium_cents"
            " OR overtime_minutes > minutes OR minutes <= 0",
            "every overtime allocation sums and stays within its minutes",
            "{n} overtime allocation(s) that do not sum",
        )
    if "overtime_plans" in table_set:
        count_check(
            db,
            checks,
            "overtime_plans_bounds",
            "SELECT COUNT(*) AS n FROM overtime_plans WHERE demand_minutes <= 0"
            " OR period_end < period_start OR premium_bps NOT BETWEEN 0 AND 10000"
            " OR unfilled_minutes > shortfall_minutes",
            "every overtime plan has demand, a sane period and premium",
            "{n} overtime plan(s) with impossible bounds",
        )
    if "payroll_lines" in table_set:
        count_check(
            db,
            checks,
            "payroll_lines_arithmetic",
            "SELECT COUNT(*) AS n FROM payroll_lines"
            " WHERE gross_cents != base_cents + premium_cents + allowance_cents"
            " OR overtime_minutes > paid_minutes",
            "every payroll line gross is base plus premium plus allowances",
            "{n} payroll line(s) that do not sum",
        )
    if "payroll_runs" in table_set:
        count_check(
            db,
            checks,
            "payroll_runs_export_hash",
            "SELECT COUNT(*) AS n FROM payroll_runs WHERE status = 'exported'"
            " AND (export_hash = '' OR length(export_hash) != 64 OR export_format = '')",
            "every exported payroll run records its format and SHA-256",
            "{n} exported payroll run(s) without a recorded hash",
        )
        count_check(
            db,
            checks,
            "payroll_runs_totals",
            "SELECT COUNT(*) AS n FROM payroll_runs r WHERE r.status != 'cancelled'"
            " AND r.gross_cents != COALESCE((SELECT SUM(l.gross_cents)"
            " FROM payroll_lines l WHERE l.run_id = r.id), 0)",
            "every payroll run total equals the sum of its lines",
            "{n} payroll run(s) whose total disagrees with their lines",
        )
    if "absence_cases" in table_set:
        count_check(
            db,
            checks,
            "absence_cases_shape",
            "SELECT COUNT(*) AS n FROM absence_cases WHERE ends_on < starts_on"
            " OR scheduled_minutes <= 0 OR cover_minutes > scheduled_minutes"
            " OR cover_staff_id = staff_id",
            "every absence case is sane and never self-covered",
            "{n} absence case(s) with impossible shape or self-cover",
        )
        count_check(
            db,
            checks,
            "absence_cases_covered_without_cover",
            "SELECT COUNT(*) AS n FROM absence_cases WHERE status = 'covered'"
            " AND (cover_staff_id IS NULL OR cover_minutes <= 0)",
            "every covered absence names its cover",
            "{n} covered absence case(s) without recorded cover",
        )
    return checks
