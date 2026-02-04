"""Doctor checks for the leisure & sport round.

Failures are broken invariants the domain enforces on write --
hospitality or zones past venue capacity, fixture crowds past
capacity or overlapping at one venue, demand that is not the
exact ceiling of crowd times rate, memberships on another
chain's tier or past site capacity, towel programmes with two
owners or none, counts that do not reconcile issued to
returned plus lost or whose loss rate and charges drift, spa
usage that is not recipe times diary, turnaround penalties
that do not follow late hours, charge lines that do not sum
to their pool and 10000 basis points, passes used past their
inclusions or admitted at the wrong venue, peak plans whose
required stock or shortfall drift or that were approved short
or by their drafter. Warnings are states an operator should
clear: venues and sites in refurbishment, postponed fixtures,
paused programmes, open turnaround jobs, draft charge runs
and peak plans.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "leisure_venues",
        "leisure_venue_capacity",
        "SELECT COUNT(*) AS n FROM leisure_venues v"
        " WHERE v.capacity <= 0 OR v.hospitality_capacity < 0"
        " OR v.hospitality_capacity > v.capacity OR v.changing_rooms < 0"
        " OR v.venue_kind NOT IN ('stadium', 'arena', 'gym', 'spa', 'leisure_centre')"
        " OR (SELECT COALESCE(SUM(z.capacity), 0) FROM leisure_venue_zones z"
        "     WHERE z.venue_id = v.id) > v.capacity",
        "hospitality and zones fit inside venue capacity",
        "{n} venue(s) whose capacity does not contain its parts",
    ),
    fail(
        "leisure_fixtures",
        "leisure_fixture_bounds",
        "SELECT COUNT(*) AS n FROM leisure_fixtures x"
        " JOIN leisure_venues v ON v.id = x.venue_id"
        " WHERE x.ends_at <= x.starts_at"
        " OR x.expected_attendance < 0 OR x.expected_attendance > v.capacity"
        " OR x.actual_attendance < 0 OR x.actual_attendance > v.capacity"
        " OR x.towels_per_attendee_bps < 0 OR x.towels_per_attendee_bps > 10000"
        " OR x.demand_towels <> ("
        "   (CASE WHEN x.status = 'completed' THEN x.actual_attendance"
        "     ELSE x.expected_attendance END) * x.towels_per_attendee_bps"
        "   + 9999) / 10000",
        "fixture crowds fit capacity and demand is the exact ceiling",
        "{n} fixture(s) with impossible crowds or demand",
    ),
    fail(
        "leisure_fixtures",
        "leisure_fixture_overlap",
        "SELECT COUNT(*) AS n FROM leisure_fixtures a"
        " JOIN leisure_fixtures b ON b.venue_id = a.venue_id AND b.id > a.id"
        " WHERE a.status IN ('scheduled', 'confirmed')"
        " AND b.status IN ('scheduled', 'confirmed')"
        " AND a.starts_at < b.ends_at AND b.starts_at < a.ends_at",
        "no two live fixtures overlap at one venue",
        "{n} overlapping live fixture pair(s)",
    ),
    fail(
        "leisure_memberships",
        "leisure_membership_chain",
        "SELECT COUNT(*) AS n FROM leisure_memberships x"
        " JOIN leisure_gym_sites s ON s.id = x.site_id"
        " JOIN leisure_membership_tiers t ON t.id = x.tier_id"
        " WHERE t.chain_id <> s.chain_id OR x.monthly_fee_cents < 0"
        " OR (x.ends_on <> '' AND x.ends_on < x.started_on)",
        "memberships sit on their site chain's tiers, in date order",
        "{n} membership(s) on a foreign tier or out of date order",
    ),
    fail(
        "leisure_gym_sites",
        "leisure_site_capacity",
        "SELECT COUNT(*) AS n FROM leisure_gym_sites s"
        " WHERE s.member_capacity <= 0 OR ("
        "   SELECT COUNT(*) FROM leisure_memberships x"
        "   WHERE x.site_id = s.id AND x.status IN ('active', 'frozen')"
        " ) > s.member_capacity",
        "live memberships fit inside site capacity",
        "{n} gym site(s) holding more members than capacity",
    ),
    fail(
        "leisure_memberships",
        "leisure_membership_duplicate",
        "SELECT COUNT(*) AS n FROM ("
        " SELECT site_id, member_ref FROM leisure_memberships"
        " WHERE status IN ('active', 'frozen')"
        " GROUP BY site_id, member_ref HAVING COUNT(*) > 1)",
        "one live membership per member per site",
        "{n} member(s) holding duplicate live memberships at a site",
    ),
    fail(
        "leisure_towel_programmes",
        "leisure_programme_owner",
        "SELECT COUNT(*) AS n FROM leisure_towel_programmes p"
        " WHERE (p.venue_id IS NULL) = (p.gym_site_id IS NULL)"
        " OR p.par_level <= 0 OR p.exchange_fee_cents < 0 OR p.loss_fee_cents < 0"
        " OR p.max_loss_bps < 0 OR p.max_loss_bps > 10000"
        " OR (SELECT COALESCE(SUM(e.par_level), 0) FROM leisure_exchange_points e"
        "     WHERE e.programme_id = p.id) > p.par_level",
        "programmes have exactly one owner and points fit the par",
        "{n} towel programme(s) with impossible owner or par",
    ),
    fail(
        "leisure_towel_counts",
        "leisure_count_reconcile",
        "SELECT COUNT(*) AS n FROM leisure_towel_counts x"
        " JOIN leisure_towel_programmes p ON p.id = x.programme_id"
        " WHERE x.issued_count < 0 OR x.returned_count < 0"
        " OR x.returned_count > x.issued_count"
        " OR x.damaged_count < 0 OR x.damaged_count > x.returned_count"
        " OR x.issued_count > p.par_level"
        " OR x.lost_count <> x.issued_count - x.returned_count"
        " OR x.loss_bps <> CASE WHEN x.issued_count = 0 THEN 0"
        "     ELSE (20000 * x.lost_count + x.issued_count)"
        "          / (2 * x.issued_count) END"
        " OR x.exchange_charge_cents"
        "     <> x.issued_count * p.exchange_fee_cents"
        " OR x.loss_charge_cents <> x.lost_count * p.loss_fee_cents"
        " OR x.total_charge_cents"
        "     <> x.exchange_charge_cents + x.loss_charge_cents"
        " OR x.exceeds_limit <> CASE WHEN x.loss_bps > p.max_loss_bps"
        "     THEN 1 ELSE 0 END",
        "counts reconcile issued, returned, lost, rate and charges",
        "{n} towel count(s) that do not reconcile",
    ),
    fail(
        "leisure_spa_treatments",
        "leisure_treatment_recipe",
        "SELECT COUNT(*) AS n FROM leisure_spa_treatments t"
        " JOIN leisure_venues v ON v.id = t.venue_id"
        " WHERE v.venue_kind NOT IN ('spa', 'leisure_centre', 'gym')"
        " OR t.duration_minutes <= 0 OR t.price_cents < 0"
        " OR t.linen_fee_cents < 0"
        " OR t.towels_per_session + t.robes_per_session"
        "     + t.sheets_per_session <= 0",
        "treatments run at treatment venues with a linen recipe",
        "{n} spa treatment(s) with impossible venue or recipe",
    ),
    fail(
        "leisure_spa_sessions",
        "leisure_session_usage",
        "SELECT COUNT(*) AS n FROM leisure_spa_sessions x"
        " JOIN leisure_spa_treatments t ON t.id = x.treatment_id"
        " WHERE x.session_count <= 0"
        " OR x.towels_used <> x.session_count * t.towels_per_session"
        " OR x.robes_used <> x.session_count * t.robes_per_session"
        " OR x.sheets_used <> x.session_count * t.sheets_per_session"
        " OR x.linen_charge_cents <> x.session_count * t.linen_fee_cents",
        "session usage is recipe times diary, charge included",
        "{n} spa session record(s) whose usage does not reconcile",
    ),
    fail(
        "leisure_turnaround_jobs",
        "leisure_job_bounds",
        "SELECT COUNT(*) AS n FROM leisure_turnaround_jobs x"
        " LEFT JOIN leisure_fixtures f ON f.id = x.fixture_id"
        " WHERE x.due_at <= x.collected_at OR x.pieces < 0"
        " OR x.weight_grams < 0 OR x.value_cents < 0"
        " OR x.penalty_bps_per_hour < 0 OR x.penalty_bps_per_hour > 10000"
        " OR (f.id IS NOT NULL AND (f.venue_id <> x.venue_id"
        "     OR x.collected_at < f.ends_at))",
        "jobs are in time order and collect after their fixture",
        "{n} turnaround job(s) with impossible bounds",
    ),
    fail(
        "leisure_turnaround_jobs",
        "leisure_job_delivery",
        "SELECT COUNT(*) AS n FROM leisure_turnaround_jobs x"
        " WHERE x.status = 'delivered' AND ("
        " x.returned_at = '' OR x.returned_at < x.collected_at"
        " OR x.turnaround_minutes <> ("
        "   CAST(strftime('%s', x.returned_at) AS INTEGER)"
        "   - CAST(strftime('%s', x.collected_at) AS INTEGER)) / 60"
        " OR x.late_minutes <> MAX(0, ("
        "   CAST(strftime('%s', x.returned_at) AS INTEGER)"
        "   - CAST(strftime('%s', x.due_at) AS INTEGER)) / 60)"
        " OR x.penalty_cents <> (2 * x.value_cents * MIN(10000,"
        "     ((x.late_minutes + 59) / 60) * x.penalty_bps_per_hour)"
        "   + 10000) / 20000)",
        "deliveries stamp turnaround, lateness and penalty exactly",
        "{n} delivered job(s) whose timing or penalty drifts",
    ),
    fail(
        "leisure_charge_runs",
        "leisure_charge_split",
        "SELECT COUNT(*) AS n FROM leisure_charge_runs r"
        " WHERE r.period_end < r.period_start OR r.pool_cents <= 0"
        " OR r.allocated_cents <> r.pool_cents"
        " OR r.driver_total <> (SELECT COALESCE(SUM(l.driver_qty), 0)"
        "     FROM leisure_charge_lines l WHERE l.run_id = r.id)"
        " OR r.pool_cents <> (SELECT COALESCE(SUM(l.allocated_cents), 0)"
        "     FROM leisure_charge_lines l WHERE l.run_id = r.id)"
        " OR 10000 <> (SELECT COALESCE(SUM(l.share_bps), 0)"
        "     FROM leisure_charge_lines l WHERE l.run_id = r.id)"
        " OR EXISTS (SELECT 1 FROM leisure_charge_lines l"
        "     WHERE l.run_id = r.id AND (l.driver_qty <= 0"
        "       OR l.share_bps < 0 OR l.allocated_cents < 0))",
        "charge lines sum to the pool and to 10000 basis points",
        "{n} charge run(s) whose split does not reconcile",
    ),
    fail(
        "leisure_charge_runs",
        "leisure_charge_second_person",
        "SELECT COUNT(*) AS n FROM leisure_charge_runs"
        " WHERE status = 'finalised'"
        " AND (finalised_by = '' OR LOWER(finalised_by) = LOWER(created_by)"
        "      OR finalised_on = '')",
        "charge runs are finalised by a second person",
        "{n} charge run(s) finalised by their drafter",
    ),
    fail(
        "leisure_season_passes",
        "leisure_pass_bounds",
        "SELECT COUNT(*) AS n FROM leisure_season_passes p"
        " WHERE p.ends_on < p.starts_on OR p.price_cents < 0"
        " OR p.included_fixtures <= 0 OR p.used_count < 0"
        " OR p.used_count > p.included_fixtures"
        " OR p.used_count <> (SELECT COUNT(*) FROM leisure_pass_admissions a"
        "     WHERE a.pass_id = p.id)",
        "passes are in date order and used counts follow admissions",
        "{n} season pass(es) with impossible bounds",
    ),
    fail(
        "leisure_pass_admissions",
        "leisure_admission_chain",
        "SELECT COUNT(*) AS n FROM leisure_pass_admissions a"
        " JOIN leisure_season_passes p ON p.id = a.pass_id"
        " JOIN leisure_fixtures f ON f.id = a.fixture_id"
        " WHERE f.venue_id <> p.venue_id OR f.status = 'cancelled'"
        " OR substr(f.starts_at, 1, 10) < p.starts_on"
        " OR substr(f.starts_at, 1, 10) > p.ends_on",
        "admissions are at the pass venue inside its season",
        "{n} admission(s) breaking the pass chain",
    ),
    fail(
        "leisure_peak_plans",
        "leisure_peak_arithmetic",
        "SELECT COUNT(*) AS n FROM leisure_peak_plans p"
        " WHERE p.period_end < p.period_start"
        " OR p.baseline_daily_towels <= 0"
        " OR p.peak_multiplier_bps < 10000 OR p.buffer_bps < 0"
        " OR p.buffer_bps > 10000 OR p.planned_stock < 0"
        " OR p.required_stock <> ("
        "   ((p.baseline_daily_towels * p.peak_multiplier_bps + 9999) / 10000)"
        "   * (10000 + p.buffer_bps) + 9999) / 10000"
        " OR p.shortfall <> MAX(0, p.required_stock - p.planned_stock)",
        "required stock and shortfall follow the exact ceilings",
        "{n} peak plan(s) whose arithmetic drifts",
    ),
    fail(
        "leisure_peak_plans",
        "leisure_peak_approval",
        "SELECT COUNT(*) AS n FROM leisure_peak_plans"
        " WHERE status = 'approved' AND (shortfall > 0"
        " OR approved_by = '' OR LOWER(approved_by) = LOWER(created_by)"
        " OR approved_on = '')",
        "peak plans are approved covered, by a second person",
        "{n} peak plan(s) approved short or by their drafter",
    ),
    fail(
        "leisure_peak_days",
        "leisure_peak_day_arithmetic",
        "SELECT COUNT(*) AS n FROM leisure_peak_days d"
        " JOIN leisure_peak_plans p ON p.id = d.plan_id"
        " WHERE d.plan_on < p.period_start OR d.plan_on > p.period_end"
        " OR d.expected_visitors < 0"
        " OR d.towels_per_visitor_bps < 0 OR d.towels_per_visitor_bps > 10000"
        " OR d.expected_towels <> ("
        "   d.expected_visitors * d.towels_per_visitor_bps + 9999) / 10000",
        "peak days sit in their plan with exact towel ceilings",
        "{n} peak day(s) with impossible date or arithmetic",
    ),
    warn(
        "leisure_venues",
        "leisure_venues_refurbishment",
        "SELECT (SELECT COUNT(*) FROM leisure_venues"
        " WHERE status = 'refurbishment')"
        " + (SELECT COUNT(*) FROM leisure_gym_sites"
        "    WHERE status = 'refurbishment') AS n",
        "no venues or gym sites left in refurbishment",
        "{n} venue(s)/site(s) left in refurbishment",
    ),
    warn(
        "leisure_fixtures",
        "leisure_fixtures_postponed",
        "SELECT COUNT(*) AS n FROM leisure_fixtures WHERE status = 'postponed'",
        "no fixtures left postponed",
        "{n} fixture(s) left postponed",
    ),
    warn(
        "leisure_towel_programmes",
        "leisure_programmes_paused",
        "SELECT COUNT(*) AS n FROM leisure_towel_programmes WHERE status = 'paused'",
        "no towel programmes left paused",
        "{n} towel programme(s) left paused",
    ),
    warn(
        "leisure_turnaround_jobs",
        "leisure_jobs_open",
        "SELECT COUNT(*) AS n FROM leisure_turnaround_jobs"
        " WHERE status IN ('collected', 'washing', 'ready')",
        "no turnaround jobs left open",
        "{n} turnaround job(s) left open",
    ),
    warn(
        "leisure_charge_runs",
        "leisure_charge_runs_draft",
        "SELECT COUNT(*) AS n FROM leisure_charge_runs WHERE status = 'draft'",
        "no charge runs left in draft",
        "{n} charge run(s) left in draft",
    ),
    warn(
        "leisure_peak_plans",
        "leisure_peak_plans_draft",
        "SELECT COUNT(*) AS n FROM leisure_peak_plans WHERE status = 'draft'",
        "no peak plans left in draft",
        "{n} peak plan(s) left in draft",
    ),
)


def leisure_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
