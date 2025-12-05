"""Doctor checks for the depot round.

Failures are broken invariants the domain enforces on write:
duplicate live rosters, programme/kit/peak totals disagreeing with
their lines, issue bounds and charges, clo ratings and zone bands,
rotation/inspection/towel arithmetic, kits out beyond stock, the
deposit identity, charge apportionment, second-person decisions
taken by their originator. Warnings are states to clear: drafts,
breaches, failed inspections, balances, shortages, peak shortfalls.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "depot_sites",
        "depot_site_counts",
        "SELECT COUNT(*) AS n FROM depot_sites WHERE dock_doors < 0 OR yard_bays < 0"
        " OR locker_count < 0 OR shower_count < 0",
        "depots carry possible door, bay, locker and shower counts",
        "{n} depot(s) with impossible facility counts",
    ),
    fail(
        "depot_shift_patterns",
        "depot_shift_terms",
        "SELECT COUNT(*) AS n FROM depot_shift_patterns WHERE headcount < 1"
        " OR sets_per_person < 1 OR shift_minutes < 1 OR shift_minutes > 960"
        " OR starts_at = ends_at",
        "shift patterns carry possible headcount, sets and length",
        "{n} shift pattern(s) with impossible terms",
    ),
    fail(
        "depot_shift_patterns",
        "depot_shift_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT depot_id, kind, starts_at, weekdays"
        " FROM depot_shift_patterns WHERE status IN ('active', 'suspended')"
        " GROUP BY depot_id, kind, starts_at, weekdays HAVING COUNT(*) > 1)",
        "one live shift pattern per depot, kind, start and weekdays",
        "{n} duplicated live shift pattern(s)",
    ),
    fail(
        "depot_uniform_programmes",
        "depot_uniform_totals",
        "SELECT COUNT(*) AS n FROM depot_uniform_programmes p WHERE"
        " p.garments_per_set <> COALESCE((SELECT SUM(qty_per_set)"
        "  FROM depot_uniform_lines l WHERE l.programme_id = p.id), 0)"
        " OR p.weekly_set_charge_cents <> COALESCE((SELECT SUM(qty_per_set"
        "  * weekly_unit_charge_cents) FROM depot_uniform_lines l"
        "  WHERE l.programme_id = p.id), 0)"
        " OR p.replacement_set_cents <> COALESCE((SELECT SUM(qty_per_set"
        "  * replacement_unit_cents) FROM depot_uniform_lines l"
        "  WHERE l.programme_id = p.id), 0)"
        " OR (p.status = 'active' AND p.garments_per_set = 0)",
        "uniform programme totals derive from their garment lines",
        "{n} uniform programme(s) whose totals disagree with their lines",
    ),
    fail(
        "depot_uniform_issues",
        "depot_uniform_issue_bounds",
        "SELECT COUNT(*) AS n FROM depot_uniform_issues i"
        " JOIN depot_uniform_programmes p ON p.id = i.programme_id WHERE"
        " i.sets_issued < 1 OR i.sets_issued > p.sets_per_person"
        " OR i.returned_sets < 0 OR i.lost_sets < 0"
        " OR i.returned_sets + i.lost_sets > i.sets_issued"
        " OR i.charge_cents <> i.sets_issued * p.weekly_set_charge_cents"
        " OR i.loss_charge_cents <> i.lost_sets * p.replacement_set_cents"
        " OR i.waived_cents < 0 OR i.waived_cents > i.loss_charge_cents"
        " OR i.net_loss_cents <> i.loss_charge_cents - i.waived_cents"
        " OR i.due_back_on < i.issued_on",
        "uniform issues account for at most their sets, charges exact",
        "{n} uniform issue(s) with inexact sets or charges",
    ),
    fail(
        "depot_uniform_issues",
        "depot_uniform_issue_duplicates",
        "SELECT COUNT(*) AS n FROM (SELECT programme_id, worker_code"
        " FROM depot_uniform_issues WHERE status IN ('issued', 'part_returned')"
        " GROUP BY programme_id, worker_code HAVING COUNT(*) > 1)",
        "one live uniform issue per wearer per programme",
        "{n} wearer(s) with duplicate live uniform issues",
    ),
    fail(
        "depot_cold_programmes",
        "depot_cold_terms",
        "SELECT COUNT(*) AS n FROM depot_cold_programmes WHERE"
        " temp_max_deci_c <= temp_min_deci_c"
        " OR (zone_kind = 'chilled' AND (temp_min_deci_c < -100"
        "  OR temp_max_deci_c > 80 OR required_clo_milli < 800))"
        " OR (zone_kind = 'frozen' AND (temp_min_deci_c < -400"
        "  OR temp_max_deci_c > -180 OR required_clo_milli < 1800))"
        " OR (zone_kind = 'deep_frozen' AND (temp_min_deci_c < -600"
        "  OR temp_max_deci_c > -250 OR required_clo_milli < 2500))"
        " OR rotation_minutes < 15 OR rotation_minutes > 240"
        " OR rest_minutes < 5 OR rest_minutes > 120"
        " OR max_fail_bps < 0 OR max_fail_bps > 5000",
        "cold programmes carry a possible zone band and clo rating",
        "{n} cold programme(s) with impossible zone terms",
    ),
    fail(
        "depot_cold_programmes",
        "depot_cold_clo",
        "SELECT COUNT(*) AS n FROM depot_cold_programmes p WHERE"
        " p.total_clo_milli <> COALESCE((SELECT SUM(clo_milli)"
        "  FROM depot_cold_garments g WHERE g.programme_id = p.id), 0)"
        " OR (p.status = 'active' AND p.total_clo_milli < p.required_clo_milli)",
        "active cold ensembles rate at or above their clo requirement",
        "{n} cold programme(s) whose clo total or rating is inexact",
    ),
    fail(
        "depot_cold_rotations",
        "depot_rotation_arithmetic",
        "SELECT COUNT(*) AS n FROM depot_cold_rotations r"
        " JOIN depot_cold_programmes p ON p.id = r.programme_id WHERE"
        " r.cycles < 1 OR r.exposure_minutes < 1 OR r.rest_minutes < 0"
        " OR r.allowed_exposure_minutes <> r.cycles * p.rotation_minutes"
        " OR r.required_rest_minutes <> (r.cycles - 1) * p.rest_minutes"
        " OR r.excess_minutes <> MAX(0, r.exposure_minutes - r.allowed_exposure_minutes)"
        " OR r.rest_shortfall_minutes <> MAX(0, r.required_rest_minutes - r.rest_minutes)"
        " OR r.result <> CASE WHEN r.excess_minutes > 0"
        "  OR r.rest_shortfall_minutes > 0 THEN 'breach' ELSE 'compliant' END",
        "rotation allowance, excess and result follow the programme",
        "{n} cold rotation(s) with inexact arithmetic",
    ),
    fail(
        "depot_cold_inspections",
        "depot_inspection_arithmetic",
        "SELECT COUNT(*) AS n FROM depot_cold_inspections i"
        " JOIN depot_cold_programmes p ON p.id = i.programme_id WHERE"
        " i.sample_count < 1 OR i.failed_count < 0 OR i.failed_count > i.sample_count"
        " OR i.fail_bps <> (2 * i.failed_count * 10000 + i.sample_count)"
        "  / (2 * i.sample_count)"
        " OR i.result <> CASE WHEN i.fail_bps > p.max_fail_bps THEN 'fail' ELSE 'pass' END"
        " OR i.next_due_on <= i.inspected_on"
        " OR LOWER(i.inspected_by) = LOWER(p.created_by)",
        "inspections derive fail share and result, second-person",
        "{n} cold inspection(s) with inexact arithmetic or sign-off",
    ),
    fail(
        "depot_agency_kits",
        "depot_kit_totals",
        "SELECT COUNT(*) AS n FROM depot_agency_kits k WHERE"
        " k.garments_per_kit <> COALESCE((SELECT SUM(qty)"
        "  FROM depot_agency_kit_lines l WHERE l.kit_id = k.id), 0)"
        " OR k.kit_charge_cents <> COALESCE((SELECT SUM(qty * unit_charge_cents)"
        "  FROM depot_agency_kit_lines l WHERE l.kit_id = k.id), 0)"
        " OR k.replacement_total_cents <> COALESCE((SELECT SUM(qty"
        "  * replacement_unit_cents) FROM depot_agency_kit_lines l"
        "  WHERE l.kit_id = k.id), 0)"
        " OR k.stock_count < 0 OR k.deposit_cents < 0"
        " OR (k.status = 'active' AND (k.garments_per_kit = 0 OR k.stock_count = 0))",
        "agency kit totals derive from their garment lines",
        "{n} agency kit(s) whose totals disagree with their lines",
    ),
    fail(
        "depot_agency_kits",
        "depot_kit_stock",
        "SELECT COUNT(*) AS n FROM depot_agency_kits k WHERE k.stock_count <"
        " (SELECT COUNT(*) FROM depot_agency_issues i"
        "  WHERE i.kit_id = k.id AND i.status = 'issued')",
        "agency kits out never exceed kit stock",
        "{n} agency kit(s) with more kits out than stock",
    ),
    fail(
        "depot_agency_issues",
        "depot_agency_identity",
        "SELECT COUNT(*) AS n FROM depot_agency_issues i"
        " JOIN depot_agency_kits k ON k.id = i.kit_id WHERE"
        " i.ends_on < i.starts_on OR i.charge_cents < 0 OR i.deposit_cents < 0"
        " OR (i.status IN ('returned', 'closed') AND ("
        "  i.returned_garments + i.missing_garments <> k.garments_per_kit"
        "  OR i.deposit_applied_cents > i.deposit_cents"
        "  OR i.deposit_applied_cents + i.refund_cents <> i.deposit_cents"
        "  OR i.deposit_applied_cents + i.balance_cents"
        "   <> i.charge_cents + i.missing_charge_cents"
        "  OR i.waived_cents < 0 OR i.waived_cents > i.balance_cents"
        "  OR i.net_balance_cents <> i.balance_cents - i.waived_cents))"
        " OR (i.status = 'closed' AND (i.net_balance_cents <> 0"
        "  OR i.closed_by = '' OR LOWER(i.closed_by) = LOWER(i.issued_by)))",
        "agency returns satisfy the deposit identity, closed second-person",
        "{n} agency issue(s) breaking the deposit identity",
    ),
    fail(
        "depot_welfare_services",
        "depot_welfare_terms",
        "SELECT COUNT(*) AS n FROM depot_welfare_services WHERE towel_stock < 1"
        " OR towel_par < 1 OR towel_par > towel_stock OR weekly_charge_cents < 0"
        " OR replacement_cents < 0 OR wash_cycle_days < 1",
        "welfare services carry possible stock, par and charges",
        "{n} welfare service(s) with impossible terms",
    ),
    fail(
        "depot_welfare_counts",
        "depot_towel_count_arithmetic",
        "SELECT COUNT(*) AS n FROM depot_welfare_counts c"
        " JOIN depot_welfare_services s ON s.id = c.service_id WHERE"
        " c.clean_count < 0 OR c.soiled_count < 0 OR c.in_use_count < 0"
        " OR c.accounted_count <> c.clean_count + c.soiled_count + c.in_use_count"
        " OR c.accounted_count > s.towel_stock"
        " OR c.missing_count <> s.towel_stock - c.accounted_count"
        " OR c.missing_charge_cents <> c.missing_count * s.replacement_cents"
        " OR c.replenish_count <> MAX(0, s.towel_par - c.clean_count)"
        " OR c.result <> CASE WHEN c.missing_count > 0 THEN 'shortage' ELSE 'ok' END",
        "towel counts reconcile to stock, par and replacement charge",
        "{n} towel count(s) with inexact arithmetic",
    ),
    fail(
        "depot_peak_plans",
        "depot_peak_totals",
        "SELECT COUNT(*) AS n FROM depot_peak_plans p"
        " JOIN depot_agency_kits k ON k.id = p.kit_id WHERE"
        " p.peak_headcount < p.base_headcount OR p.base_headcount < 1"
        " OR p.worker_weeks <> COALESCE((SELECT SUM(agency_workers)"
        "  FROM depot_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR p.peak_workers <> COALESCE((SELECT MAX(agency_workers)"
        "  FROM depot_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR p.total_sets <> COALESCE((SELECT SUM(sets_needed)"
        "  FROM depot_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR p.total_charge_cents <> COALESCE((SELECT SUM(charge_cents)"
        "  FROM depot_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR k.depot_id <> p.depot_id"
        " OR (p.status IN ('confirmed', 'completed') AND (p.worker_weeks = 0"
        "  OR p.confirmed_by = '' OR LOWER(p.confirmed_by) = LOWER(p.created_by)))",
        "peak plan totals derive from their weeks, confirmed second-person",
        "{n} peak plan(s) whose totals disagree with their lines",
    ),
    fail(
        "depot_peak_lines",
        "depot_peak_line_bounds",
        "SELECT COUNT(*) AS n FROM depot_peak_lines l"
        " JOIN depot_peak_plans p ON p.id = l.plan_id"
        " JOIN depot_agency_kits k ON k.id = p.kit_id WHERE"
        " l.agency_workers < 1 OR l.agency_workers > p.peak_headcount"
        " OR l.week_start < p.period_start OR l.week_start > p.period_end"
        " OR l.sets_needed <> l.agency_workers * p.sets_per_person"
        " OR l.charge_cents <> l.agency_workers * k.kit_charge_cents",
        "peak weeks sit inside the plan and price from its kit",
        "{n} peak week(s) outside plan bounds or mispriced",
    ),
    fail(
        "depot_charge_runs",
        "depot_charge_apportionment",
        "SELECT COUNT(*) AS n FROM depot_charge_runs r WHERE r.total_cents < 1"
        " OR (r.status = 'finalised' AND ("
        "  r.total_cents <> COALESCE((SELECT SUM(amount_cents)"
        "   FROM depot_charge_lines l WHERE l.run_id = r.id), 0)"
        "  OR 10000 <> COALESCE((SELECT SUM(share_bps)"
        "   FROM depot_charge_lines l WHERE l.run_id = r.id), 0)"
        "  OR r.finalised_by = ''"
        "  OR LOWER(r.finalised_by) = LOWER(r.created_by)))",
        "finalised charge runs apportion cents and shares exactly",
        "{n} charge run(s) whose lines do not apportion exactly",
    ),
    warn(
        "depot_cold_rotations",
        "depot_rotation_breaches",
        "SELECT COUNT(*) AS n FROM depot_cold_rotations WHERE result = 'breach'",
        "no cold rotations in breach of exposure or rest",
        "{n} cold rotation(s) in breach",
    ),
    warn(
        "depot_cold_inspections",
        "depot_inspections_failed",
        "SELECT COUNT(*) AS n FROM depot_cold_inspections WHERE result = 'fail'",
        "no failed cold inspections awaiting action",
        "{n} failed cold inspection(s)",
    ),
    warn(
        "depot_agency_issues",
        "depot_agency_balances",
        "SELECT COUNT(*) AS n FROM depot_agency_issues"
        " WHERE status = 'returned' AND net_balance_cents > 0",
        "no agency balances awaiting settlement",
        "{n} agency issue(s) with a balance owing",
    ),
    warn(
        "depot_welfare_counts",
        "depot_towel_shortages",
        "SELECT COUNT(*) AS n FROM depot_welfare_services s WHERE s.status = 'active'"
        " AND COALESCE((SELECT c.missing_count FROM depot_welfare_counts c"
        "  WHERE c.service_id = s.id ORDER BY c.counted_on DESC, c.id DESC"
        "  LIMIT 1), 0) > 0",
        "no welfare services short of towels at latest count",
        "{n} welfare service(s) short of towels",
    ),
    warn(
        "depot_peak_plans",
        "depot_peak_short_kits",
        "SELECT COUNT(*) AS n FROM depot_peak_plans p"
        " JOIN depot_agency_kits k ON k.id = p.kit_id"
        " WHERE p.status = 'confirmed' AND p.peak_workers > k.stock_count",
        "no confirmed peak plans short of agency kits",
        "{n} confirmed peak plan(s) short of kits",
    ),
    warn(
        "depot_charge_runs",
        "depot_drafts_unfinished",
        "SELECT (SELECT COUNT(*) FROM depot_sites WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_uniform_programmes WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_cold_programmes WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_agency_kits WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_welfare_services WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_peak_plans WHERE status = 'draft')"
        " + (SELECT COUNT(*) FROM depot_charge_runs WHERE status = 'draft') AS n",
        "no depot records left in draft",
        "{n} depot record(s) left in draft",
    ),
)


def depot_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
