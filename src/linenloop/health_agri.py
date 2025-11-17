"""Doctor checks for the agri round.

Failures are broken invariants the domain enforces on write -- a
site over capacity, cohorts overlapping a season or exceeding
their site, garment issues over the cohort allowance or whose
returns, losses and lost charge do not reconcile, hygiene
programmes below their zone minimum, audits whose score, result
or corrective state disagrees with their counts, peak plans whose
week allocations do not apportion capacity exactly, soil charges
whose grade lines do not sum to base, surcharge and total, and
accommodation blocks whose weeks do not reconcile to bed-week
totals. Warnings are states an operator should clear: audits in
corrective action, draft peak plans, assessed soil charges
awaiting a decision, draft holdings and programmes.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "agri_sites",
        "agri_site_bounds",
        "SELECT COUNT(*) AS n FROM agri_sites WHERE worker_capacity <= 0 OR area_centihectares < 0",
        "sites carry possible capacity and area",
        "{n} site(s) with impossible capacity or area",
    ),
    fail(
        "agri_cohorts",
        "agri_cohort_bounds",
        "SELECT COUNT(*) AS n FROM agri_cohorts c JOIN agri_sites s ON s.id = c.site_id"
        " WHERE c.headcount <= 0 OR c.headcount > s.worker_capacity"
        " OR c.sets_per_worker < 1 OR c.ends_on < c.starts_on",
        "cohorts fit their site and season",
        "{n} cohort(s) over site capacity or with impossible terms",
    ),
    fail(
        "agri_cohorts",
        "agri_cohort_overlaps",
        "SELECT COUNT(*) AS n FROM agri_cohorts a JOIN agri_cohorts b"
        " ON b.site_id = a.site_id AND b.season = a.season AND b.id > a.id"
        " WHERE a.status IN ('planned', 'active') AND b.status IN ('planned', 'active')"
        " AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "one live cohort per site, season and span",
        "{n} overlapping live cohort pair(s) on one site",
    ),
    fail(
        "agri_garment_issues",
        "agri_issue_amounts",
        "SELECT COUNT(*) AS n FROM agri_garment_issues"
        " WHERE quantity <= 0 OR unit_price_cents <= 0"
        " OR total_cents <> quantity * unit_price_cents"
        " OR replacement_bps < 0 OR replacement_bps > 10000"
        " OR returned_quantity < 0 OR lost_quantity < 0"
        " OR returned_quantity + lost_quantity > quantity"
        " OR lost_charge_cents < 0"
        " OR lost_charge_cents > lost_quantity * unit_price_cents",
        "garment issues price and reconcile returns and losses",
        "{n} garment issue(s) with inexact amounts",
    ),
    fail(
        "agri_garment_issues",
        "agri_issue_allowance",
        "SELECT COUNT(*) AS n FROM (SELECT i.cohort_id, i.garment_kind"
        " FROM agri_garment_issues i JOIN agri_cohorts c ON c.id = i.cohort_id"
        " WHERE i.status <> 'closed' GROUP BY i.cohort_id, i.garment_kind"
        " HAVING SUM(i.quantity) > MAX(c.headcount * c.sets_per_worker))",
        "live issues stay inside the cohort allowance per garment kind",
        "{n} cohort garment kind(s) issued over allowance",
    ),
    fail(
        "agri_garment_issues",
        "agri_issue_close",
        "SELECT COUNT(*) AS n FROM agri_garment_issues WHERE status = 'closed' AND ("
        " returned_quantity + lost_quantity <> quantity OR closed_by = ''"
        " OR (lost_charge_cents > 0 AND LOWER(closed_by) = LOWER(issued_by)))",
        "closed issues are fully returned, write-offs second-person",
        "{n} closed garment issue(s) breaking close rules",
    ),
    fail(
        "agri_hygiene_programmes",
        "agri_programme_terms",
        "SELECT COUNT(*) AS n FROM agri_hygiene_programmes p"
        " JOIN agri_sites s ON s.id = p.site_id"
        " WHERE p.wearers <= 0 OR p.wearers > s.worker_capacity"
        " OR p.unit_price_cents <= 0 OR p.ends_on < p.starts_on"
        " OR p.operating_days_per_week < 1 OR p.operating_days_per_week > 7"
        " OR p.pass_threshold_bps < 1 OR p.pass_threshold_bps > 10000"
        " OR p.changes_per_day < CASE p.zone_kind"
        "   WHEN 'cooked' THEN 2 WHEN 'high_care' THEN 2"
        "   WHEN 'allergen' THEN 3 WHEN 'sterile' THEN 3 ELSE 1 END",
        "hygiene programmes meet zone minimums and site capacity",
        "{n} hygiene programme(s) below zone minimum or over capacity",
    ),
    fail(
        "agri_hygiene_audits",
        "agri_audit_arithmetic",
        "SELECT COUNT(*) AS n FROM agri_hygiene_audits"
        " WHERE checks_total <= 0 OR checks_passed < 0 OR checks_passed > checks_total"
        " OR score_bps < 0 OR score_bps > 10000"
        " OR result <> CASE WHEN score_bps >= threshold_bps THEN 'pass' ELSE 'fail' END"
        " OR (result = 'fail' AND status = 'recorded')"
        " OR (result = 'pass' AND status = 'corrective')"
        " OR (status = 'corrective' AND corrective_due_on = '')",
        "audit score, result and corrective state agree",
        "{n} hygiene audit(s) with inexact score or state",
    ),
    fail(
        "agri_hygiene_audits",
        "agri_audit_close",
        "SELECT COUNT(*) AS n FROM agri_hygiene_audits WHERE status = 'closed' AND ("
        " closed_by = '' OR (result = 'fail' AND (close_note = ''"
        " OR LOWER(closed_by) = LOWER(auditor))))",
        "failed audits close second-person with a note",
        "{n} closed audit(s) breaking corrective close rules",
    ),
    fail(
        "agri_peak_plans",
        "agri_peak_terms",
        "SELECT COUNT(*) AS n FROM agri_peak_plans"
        " WHERE base_daily_pieces <= 0 OR peak_daily_pieces < base_daily_pieces"
        " OR capacity_pieces <= 0 OR period_end < period_start OR uplift_bps < 0",
        "peak plans carry a real peak and capacity",
        "{n} peak plan(s) with impossible terms",
    ),
    fail(
        "agri_peak_plans",
        "agri_peak_apportionment",
        "SELECT COUNT(*) AS n FROM agri_peak_plans p"
        " WHERE p.status IN ('approved', 'active', 'completed') AND ("
        " p.forecast_pieces <> COALESCE((SELECT SUM(forecast_pieces)"
        "   FROM agri_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR p.allocated_pieces <> COALESCE((SELECT SUM(allocated_pieces)"
        "   FROM agri_peak_lines l WHERE l.plan_id = p.id), 0)"
        " OR p.allocated_pieces <> MIN(p.capacity_pieces, p.forecast_pieces)"
        " OR p.shortfall_pieces <> p.forecast_pieces - p.allocated_pieces"
        " OR p.approved_by = '' OR LOWER(p.approved_by) = LOWER(p.planned_by))",
        "approved plans apportion capacity across weeks exactly, second-person",
        "{n} peak plan(s) whose weeks do not apportion exactly",
    ),
    fail(
        "agri_peak_lines",
        "agri_peak_line_bounds",
        "SELECT COUNT(*) AS n FROM agri_peak_lines l"
        " JOIN agri_peak_plans p ON p.id = l.plan_id"
        " WHERE l.forecast_pieces <= 0 OR l.allocated_pieces < 0"
        " OR l.allocated_pieces > l.forecast_pieces"
        " OR l.shortfall_pieces <> l.forecast_pieces - l.allocated_pieces"
        " AND p.status IN ('approved', 'active', 'completed')"
        " OR l.week_start < p.period_start OR l.week_start > p.period_end",
        "peak week lines sit in period and inside forecast",
        "{n} peak week line(s) with impossible bounds",
    ),
    fail(
        "agri_soil_charges",
        "agri_soil_reconciliation",
        "SELECT COUNT(*) AS n FROM agri_soil_charges c"
        " WHERE c.status IN ('assessed', 'approved', 'waived') AND ("
        " c.base_cents <> COALESCE((SELECT SUM(base_cents) FROM agri_soil_lines l"
        "   WHERE l.charge_id = c.id), 0)"
        " OR c.surcharge_cents <> COALESCE((SELECT SUM(surcharge_cents)"
        "   FROM agri_soil_lines l WHERE l.charge_id = c.id), 0)"
        " OR c.total_cents <> c.base_cents + c.surcharge_cents"
        " OR c.total_cents <> COALESCE((SELECT SUM(total_cents)"
        "   FROM agri_soil_lines l WHERE l.charge_id = c.id), 0)"
        " OR c.assessed_by = '')",
        "assessed soil charges reconcile to their grade lines",
        "{n} soil charge(s) that do not reconcile",
    ),
    fail(
        "agri_soil_charges",
        "agri_soil_decision",
        "SELECT COUNT(*) AS n FROM agri_soil_charges"
        " WHERE status IN ('approved', 'waived') AND (decided_by = ''"
        " OR LOWER(decided_by) = LOWER(assessed_by))",
        "soil charges are decided by a second person",
        "{n} soil charge(s) decided by their assessor",
    ),
    fail(
        "agri_soil_lines",
        "agri_soil_line_bounds",
        "SELECT COUNT(*) AS n FROM agri_soil_lines"
        " WHERE pieces <= 0 OR rate_cents <= 0 OR base_cents <> pieces * rate_cents"
        " OR surcharge_cents < 0 OR total_cents < 0"
        " OR (total_cents > 0 AND total_cents <> base_cents + surcharge_cents)",
        "soil grade lines price pieces at their rate",
        "{n} soil grade line(s) with inexact amounts",
    ),
    fail(
        "agri_accommodation_blocks",
        "agri_block_reconciliation",
        "SELECT COUNT(*) AS n FROM agri_accommodation_blocks b"
        " JOIN agri_sites s ON s.id = b.site_id"
        " WHERE b.beds <= 0 OR b.beds > s.worker_capacity OR b.ends_on < b.starts_on"
        " OR b.occupied_bed_weeks <> COALESCE((SELECT SUM(occupied_beds)"
        "   FROM agri_accommodation_weeks w WHERE w.block_id = b.id), 0)"
        " OR b.linen_pieces <> COALESCE((SELECT SUM(linen_pieces)"
        "   FROM agri_accommodation_weeks w WHERE w.block_id = b.id), 0)"
        " OR b.charge_cents <> COALESCE((SELECT SUM(charge_cents)"
        "   FROM agri_accommodation_weeks w WHERE w.block_id = b.id), 0)",
        "accommodation blocks reconcile to their occupied weeks",
        "{n} accommodation block(s) that do not reconcile",
    ),
    fail(
        "agri_accommodation_weeks",
        "agri_week_bounds",
        "SELECT COUNT(*) AS n FROM agri_accommodation_weeks w"
        " JOIN agri_accommodation_blocks b ON b.id = w.block_id"
        " WHERE w.occupied_beds < 0 OR w.occupied_beds > b.beds"
        " OR w.linen_pieces <> w.occupied_beds * b.sets_per_bed * b.changes_per_week"
        " OR w.charge_cents <> w.linen_pieces * b.unit_price_cents"
        " OR w.week_start < b.starts_on OR w.week_start > b.ends_on",
        "occupied weeks derive pieces and charge from the block",
        "{n} accommodation week(s) with inexact pieces or charge",
    ),
    warn(
        "agri_hygiene_audits",
        "agri_audits_corrective",
        "SELECT COUNT(*) AS n FROM agri_hygiene_audits WHERE status = 'corrective'",
        "no hygiene audits awaiting corrective close",
        "{n} hygiene audit(s) in corrective action",
    ),
    warn(
        "agri_peak_plans",
        "agri_peak_plans_draft",
        "SELECT COUNT(*) AS n FROM agri_peak_plans WHERE status = 'draft'",
        "no harvest peak plans left in draft",
        "{n} peak plan(s) left in draft",
    ),
    warn(
        "agri_soil_charges",
        "agri_soil_charges_assessed",
        "SELECT COUNT(*) AS n FROM agri_soil_charges WHERE status = 'assessed'",
        "no soil charges awaiting a decision",
        "{n} soil charge(s) awaiting approval or waiver",
    ),
    warn(
        "agri_holdings",
        "agri_holdings_draft",
        "SELECT COUNT(*) AS n FROM agri_holdings WHERE status = 'draft'",
        "no holdings left in draft",
        "{n} holding(s) left in draft",
    ),
    warn(
        "agri_hygiene_programmes",
        "agri_programmes_draft",
        "SELECT COUNT(*) AS n FROM agri_hygiene_programmes WHERE status = 'draft'",
        "no hygiene programmes left in draft",
        "{n} hygiene programme(s) left in draft",
    ),
)


def agri_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
