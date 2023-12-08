"""Workforce tables. Composed into the snapshot spec (export v34).

Skills, requirements and assessments travel so a restored database
keeps its staffing standards; bids and awards travel so fairness
history survives; overtime plans, payroll runs and absence cases
travel because each is evidence behind money already committed.
Parents are declared before children so import satisfies the foreign
keys (``staff``, ``plants``, ``staff_leave`` and ``roster_shifts``
are core/people tables, already exported earlier). Column order is
exactly the migration order; the export test pins both.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "workforce_skills": column_tuple("id code name category description status created_at"),
    "skill_requirements": column_tuple(
        "id code skill_id role plant_id min_level min_holders effective_from "
        "effective_to status created_at "
    ),
    "staff_skills": column_tuple(
        "id staff_id skill_id level assessed_on expires_on assessor evidence created_at"
    ),
    "absence_cases": column_tuple(
        "id code staff_id leave_id kind starts_on ends_on scheduled_minutes "
        "cover_staff_id cover_minutes status reason reported_by closed_at created_at "
    ),
    "open_shifts": column_tuple(
        "id code plant_id role starts_at ends_at break_minutes headcount skill_id "
        "min_level award_policy bidding_closes_at absence_case_id status notes "
        "created_at "
    ),
    "shift_bids": column_tuple(
        "id open_shift_id staff_id preference_rank status reason created_at decided_at"
    ),
    "shift_awards": column_tuple(
        "id open_shift_id bid_id staff_id roster_shift_id rank_position reason "
        "cost_cents awarded_by awarded_at "
    ),
    "overtime_plans": column_tuple(
        "id code plant_id role skill_id min_level period_start period_end "
        "demand_minutes rostered_minutes shortfall_minutes unfilled_minutes premium_bps "
        "max_overtime_minutes total_cost_cents premium_cost_cents status actor "
        "created_at decided_at "
    ),
    "overtime_allocations": column_tuple(
        "id plan_id staff_id minutes overtime_minutes hourly_rate_cents base_cents "
        "premium_cents total_cents rank_position reason "
    ),
    "payroll_runs": column_tuple(
        "id code period_start period_end premium_bps night_allowance_cents "
        "weekend_allowance_cents status staff_count paid_minutes overtime_minutes "
        "base_cents premium_cents allowance_cents gross_cents export_format export_hash "
        "exported_at actor created_at finalised_at "
    ),
    "payroll_lines": column_tuple(
        "id run_id staff_id shifts paid_minutes contract_minutes overtime_minutes "
        "hourly_rate_cents night_shifts weekend_shifts base_cents premium_cents "
        "allowance_cents gross_cents "
    ),
}
