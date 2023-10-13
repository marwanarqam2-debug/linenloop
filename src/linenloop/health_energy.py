"""Doctor checks for energy: persisted optimisation stays coherent.

The invariants are the ones the domain enforces on write -- bands
that do not overlap, shift plans that never cost more than baseline,
recovered heat within the thermodynamic maximum, tank levels within
capacity, settled events carrying settlement money, curve lines
ranked by marginal cost. A scheduled demand-response event whose
window has passed unsettled is a warning: someone owes a settlement.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def energy_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "tariff_bands" in table_set:
        count_check(
            db,
            checks,
            "tariff_bands_overlap",
            "SELECT COUNT(*) AS n FROM tariff_bands a JOIN tariff_bands b"
            " ON a.tariff_id = b.tariff_id AND a.id < b.id"
            " AND (a.weekday_mask & b.weekday_mask) != 0"
            " AND a.start_minute < b.end_minute AND b.start_minute < a.end_minute",
            "no tariff bands overlap",
            "{n} overlapping tariff band pair(s)",
        )
        count_check(
            db,
            checks,
            "tariff_bands_bad_window",
            "SELECT COUNT(*) AS n FROM tariff_bands WHERE end_minute <= start_minute"
            " OR start_minute < 0 OR end_minute > 1440 OR millicents_per_kwh < 0",
            "every band window and price is sane",
            "{n} tariff band(s) out of range",
        )
    if "energy_tariffs" in table_set:
        count_check(
            db,
            checks,
            "tariffs_active_without_bands",
            "SELECT COUNT(*) AS n FROM energy_tariffs t WHERE t.status = 'active'"
            " AND NOT EXISTS (SELECT 1 FROM tariff_bands b WHERE b.tariff_id = t.id)",
            "every active tariff prices something",
            "{n} active tariff(s) with no bands",
        )
    if "shift_plans" in table_set:
        count_check(
            db,
            checks,
            "shift_plans_worse_than_baseline",
            "SELECT COUNT(*) AS n FROM shift_plans"
            " WHERE optimised_cost_cents > baseline_cost_cents"
            " OR savings_cents != baseline_cost_cents - optimised_cost_cents",
            "every shift plan beats or matches its baseline",
            "{n} shift plan(s) worse than baseline or mis-summed",
        )
    if "shift_plan_jobs" in table_set:
        count_check(
            db,
            checks,
            "shift_plan_jobs_outside_window",
            "SELECT COUNT(*) AS n FROM shift_plan_jobs"
            " WHERE chosen_start_minute < earliest_minute"
            " OR chosen_start_minute + duration_minutes > latest_finish_minute",
            "every shifted job sits inside its window",
            "{n} shifted job(s) outside their window",
        )
    if "heat_recovery_runs" in table_set:
        count_check(
            db,
            checks,
            "heat_runs_above_maximum",
            "SELECT COUNT(*) AS n FROM heat_recovery_runs"
            " WHERE recovered_milli_kwh > max_milli_kwh OR payback_months < 0",
            "recovered heat never exceeds the maximum",
            "{n} heat run(s) above the thermodynamic maximum",
        )
    if "water_reuse_days" in table_set:
        count_check(
            db,
            checks,
            "water_days_above_capacity",
            "SELECT COUNT(*) AS n FROM water_reuse_days d"
            " JOIN water_reuse_runs r ON r.id = d.run_id"
            " JOIN reclaim_tanks t ON t.id = r.tank_id"
            " WHERE d.level_litres > t.capacity_litres OR d.level_litres < 0",
            "tank levels stay within capacity",
            "{n} water day(s) above capacity",
        )
        count_check(
            db,
            checks,
            "water_days_above_quality_ceiling",
            "SELECT COUNT(*) AS n FROM water_reuse_days d"
            " JOIN water_reuse_runs r ON r.id = d.run_id"
            " JOIN reclaim_tanks t ON t.id = r.tank_id"
            " WHERE d.level_litres > 0 AND d.conc_milli_mg_l > t.max_conc_milli_mg_l",
            "tank concentration stays under its ceiling",
            "{n} water day(s) above the quality ceiling",
        )
    if "dr_events" in table_set:
        count_check(
            db,
            checks,
            "dr_settled_without_money",
            "SELECT COUNT(*) AS n FROM dr_events WHERE status = 'settled'"
            " AND (net_cents IS NULL OR performance_bps IS NULL"
            " OR net_cents != incentive_cents - penalty_cents)",
            "every settled event carries coherent settlement money",
            "{n} settled event(s) with missing or mis-summed money",
        )
        count_check(
            db,
            checks,
            "dr_events_overdue_unsettled",
            "SELECT COUNT(*) AS n FROM dr_events WHERE status IN ('scheduled', 'notified')"
            " AND window_end < datetime('now')",
            "no demand-response event is overdue unsettled",
            "{n} demand-response event(s) overdue unsettled",
            status="warn",
        )
    if "abatement_curve_lines" in table_set:
        count_check(
            db,
            checks,
            "abatement_lines_out_of_order",
            "SELECT COUNT(*) AS n FROM abatement_curve_lines a"
            " JOIN abatement_curve_lines b ON a.run_id = b.run_id AND a.rank < b.rank"
            " WHERE a.cents_per_tonne > b.cents_per_tonne"
            " OR a.cumulative_kg > b.cumulative_kg",
            "curve lines rank by marginal cost with rising cumulative abatement",
            "{n} abatement line pair(s) out of order",
        )
    if "tariff_comparisons" in table_set:
        count_check(
            db,
            checks,
            "tariff_comparisons_mis_summed",
            "SELECT COUNT(*) AS n FROM tariff_comparisons"
            " WHERE savings_cents != ABS(cost_a_cents - cost_b_cents)",
            "comparison savings match the billed difference",
            "{n} tariff comparison(s) mis-summed",
        )
    return checks
