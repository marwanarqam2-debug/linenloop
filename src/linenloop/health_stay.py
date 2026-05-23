"""Doctor checks for the stay round: write-time invariants as failures,
operator states to clear as warnings. No clock: overdue is the overview's.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "stay_properties",
        "stay_property_terms",
        "SELECT COUNT(*) AS n FROM stay_properties"
        " WHERE kind NOT IN ('serviced_apartments', 'holiday_park', 'student_hall')"
        " OR checkout_time >= checkin_time",
        "properties carry possible kinds and turnover windows",
        "{n} stay property(ies) with impossible terms",
    ),
    fail(
        "stay_units",
        "stay_unit_terms",
        "SELECT COUNT(*) AS n FROM stay_units u"
        " JOIN stay_properties p ON p.id = u.property_id"
        " WHERE u.sleeps < 1 OR u.sleeps > 20 OR u.bedrooms < 0 OR u.bathrooms < 0"
        " OR u.accessible NOT IN (0, 1)"
        " OR (p.kind = 'serviced_apartments'"
        "     AND u.unit_kind NOT IN ('apartment', 'studio'))"
        " OR (p.kind = 'holiday_park'"
        "     AND u.unit_kind NOT IN ('lodge', 'pitch', 'apartment'))"
        " OR (p.kind = 'student_hall'"
        "     AND u.unit_kind NOT IN ('ensuite_room', 'shared_room', 'studio'))"
        " OR (u.unit_kind = 'ensuite_room' AND u.sleeps <> 1)"
        " OR (u.unit_kind = 'shared_room' AND u.sleeps < 2)"
        " OR (u.unit_kind = 'pitch' AND u.bedrooms <> 0)",
        "units fit their property kind and capacity rules",
        "{n} stay unit(s) with impossible kind or capacity",
    ),
    fail(
        "stay_packs",
        "stay_pack_terms",
        "SELECT COUNT(*) AS n FROM stay_packs"
        " WHERE par_sets < 1 OR price_cents <= 0"
        " OR unit_kind NOT IN ('any', 'apartment', 'studio', 'lodge', 'pitch',"
        "     'ensuite_room', 'shared_room')"
        " OR (status = 'active' AND (approved_by = '' OR approved_on = ''"
        "     OR LOWER(approved_by) = LOWER(created_by)"
        "     OR NOT EXISTS (SELECT 1 FROM stay_pack_lines l"
        "                    WHERE l.pack_id = stay_packs.id)))",
        "packs carry possible par and second-person activation",
        "{n} linen pack(s) with impossible terms or activation",
    ),
    fail(
        "stay_pack_lines",
        "stay_pack_line_terms",
        "SELECT COUNT(*) AS n FROM stay_pack_lines"
        " WHERE qty_per_set < 1 OR qty_per_set > 100 OR replacement_cents < 0",
        "pack lines carry possible quantities and snapshots",
        "{n} pack line(s) with impossible terms",
    ),
    fail(
        "stay_seasons",
        "stay_season_overlap",
        "SELECT COUNT(*) AS n FROM stay_seasons a"
        " JOIN stay_seasons b ON b.property_id = a.property_id AND b.id > a.id"
        " WHERE a.status IN ('draft', 'open') AND b.status IN ('draft', 'open')"
        " AND a.opens_on <= b.closes_on AND b.opens_on <= a.closes_on",
        "live seasons of one property never overlap",
        "{n} overlapping live season pair(s)",
    ),
    fail(
        "stay_seasons",
        "stay_season_terms",
        "SELECT COUNT(*) AS n FROM stay_seasons"
        " WHERE closes_on < opens_on OR peak_bps < 0 OR peak_bps > 10000",
        "seasons carry possible windows and peak uplifts",
        "{n} season(s) with impossible terms",
    ),
    fail(
        "stay_bookings",
        "stay_booking_terms",
        "SELECT COUNT(*) AS n FROM stay_bookings b"
        " JOIN stay_units u ON u.id = b.unit_id"
        " JOIN stay_properties p ON p.id = u.property_id"
        " WHERE b.departs_on <= b.arrives_on OR b.party_size < 1"
        " OR b.party_size > u.sleeps OR p.kind = 'student_hall'"
        " OR b.channel NOT IN ('direct', 'agent', 'operator', 'university')"
        " OR (b.status = 'checked_in' AND (b.checked_in_on = ''"
        "     OR b.checked_in_on < b.arrives_on OR b.checked_in_on >= b.departs_on))"
        " OR (b.status = 'checked_out' AND (b.checked_out_on = ''"
        "     OR b.checked_out_on <= b.arrives_on"
        "     OR b.checked_out_on > b.departs_on))",
        "bookings fit their unit, span and property kind",
        "{n} booking(s) with impossible terms",
    ),
    fail(
        "stay_bookings",
        "stay_booking_overlap",
        "SELECT COUNT(*) AS n FROM stay_bookings a"
        " JOIN stay_bookings b ON b.unit_id = a.unit_id AND b.id > a.id"
        " WHERE a.status IN ('reserved', 'checked_in')"
        " AND b.status IN ('reserved', 'checked_in')"
        " AND a.arrives_on < b.departs_on AND b.arrives_on < a.departs_on",
        "live bookings of one unit never overlap",
        "{n} overlapping live booking pair(s)",
    ),
    fail(
        "stay_bookings",
        "stay_booking_park_season",
        "SELECT COUNT(*) AS n FROM stay_bookings b"
        " JOIN stay_units u ON u.id = b.unit_id"
        " JOIN stay_properties p ON p.id = u.property_id"
        " WHERE p.kind = 'holiday_park'"
        " AND b.status IN ('reserved', 'checked_in', 'checked_out')"
        " AND NOT EXISTS (SELECT 1 FROM stay_seasons s"
        "     WHERE s.property_id = p.id AND s.status IN ('open', 'closed')"
        "     AND s.opens_on <= b.arrives_on"
        "     AND date(b.departs_on, '-1 day') <= s.closes_on)",
        "park bookings fall inside a season that opened",
        "{n} park booking(s) outside any opened season",
    ),
    fail(
        "stay_changeovers",
        "stay_changeover_terms",
        "SELECT COUNT(*) AS n FROM stay_changeovers c"
        " JOIN stay_packs pk ON pk.id = c.pack_id"
        " JOIN stay_units u ON u.id = c.unit_id"
        " WHERE c.window_end <= c.window_start OR c.sets_required <> pk.par_sets"
        " OR c.quoted_charge_cents < 0 OR c.peak_bps < 0 OR c.peak_bps > 10000"
        " OR (pk.unit_kind <> 'any' AND pk.unit_kind <> u.unit_kind)"
        " OR (c.status = 'completed' AND (c.completed_on = ''"
        "     OR c.completed_on < c.scheduled_on OR c.actual_sets < 0))",
        "changeovers carry exact par, windows and completion",
        "{n} changeover(s) with impossible terms",
    ),
    fail(
        "stay_changeovers",
        "stay_changeover_double_booked",
        "SELECT COUNT(*) AS n FROM stay_changeovers a"
        " JOIN stay_changeovers b ON b.id > a.id"
        " AND (b.unit_id = a.unit_id OR b.crew_code = a.crew_code)"
        " WHERE a.status IN ('scheduled', 'in_progress')"
        " AND b.status IN ('scheduled', 'in_progress')"
        " AND a.scheduled_on = b.scheduled_on"
        " AND a.window_start < b.window_end AND b.window_start < a.window_end",
        "no unit or crew is double-booked in a window",
        "{n} double-booked changeover pair(s)",
    ),
    fail(
        "stay_term_contracts",
        "stay_term_terms",
        "SELECT COUNT(*) AS n FROM stay_term_contracts t"
        " JOIN stay_units u ON u.id = t.unit_id"
        " JOIN stay_properties p ON p.id = u.property_id"
        " WHERE p.kind <> 'student_hall' OR t.weeks < 1 OR t.weeks > 104"
        " OR CAST(julianday(t.ends_on) - julianday(t.starts_on) + 1 AS INTEGER)"
        "    <> t.weeks * 7"
        " OR t.total_charge_cents <> t.weekly_charge_cents * t.weeks"
        " OR t.deposit_cents < 0 OR t.deposit_cents > t.total_charge_cents"
        " OR (t.status IN ('active', 'completed', 'terminated')"
        "     AND (t.move_in_on = '' OR t.move_in_on < t.starts_on"
        "          OR t.move_in_on > t.ends_on))",
        "term contracts are whole weeks in student halls",
        "{n} term contract(s) with impossible terms",
    ),
    fail(
        "stay_term_contracts",
        "stay_term_overlap",
        "SELECT COUNT(*) AS n FROM stay_term_contracts a"
        " JOIN stay_term_contracts b ON b.unit_id = a.unit_id AND b.id > a.id"
        " WHERE a.status IN ('draft', 'active') AND b.status IN ('draft', 'active')"
        " AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "live term contracts of one room never overlap",
        "{n} overlapping live term contract pair(s)",
    ),
    fail(
        "stay_damage_claims",
        "stay_claim_terms",
        "SELECT COUNT(*) AS n FROM stay_damage_claims"
        " WHERE (booking_id IS NULL) = (term_contract_id IS NULL)"
        " OR quantity < 1 OR unit_charge_cents <= 0"
        " OR total_cents <> quantity * unit_charge_cents"
        " OR (status IN ('approved', 'rejected', 'waived', 'settled')"
        "     AND (decided_by = '' OR decided_on = ''"
        "          OR LOWER(decided_by) = LOWER(created_by)))"
        " OR (status = 'settled' AND (settled_by = '' OR settled_on = ''"
        "     OR settled_on < decided_on"
        "     OR LOWER(settled_by) = LOWER(decided_by)"
        "     OR LOWER(settled_by) = LOWER(created_by)))",
        "claims name one occupancy and move second-person",
        "{n} damage claim(s) with impossible terms or decisions",
    ),
    fail(
        "stay_charge_runs",
        "stay_charge_run_reconcile",
        "SELECT COUNT(*) AS n FROM stay_charge_runs r"
        " WHERE r.period_end < r.period_start OR r.shared_pool_cents < 0"
        " OR r.total_cents <> (SELECT COALESCE(SUM(amount_cents), 0)"
        "     FROM stay_charge_lines l WHERE l.run_id = r.id)"
        " OR r.line_count <> (SELECT COUNT(*) FROM stay_charge_lines l"
        "     WHERE l.run_id = r.id)"
        " OR (SELECT COALESCE(SUM(amount_cents), 0) FROM stay_charge_lines l"
        "     WHERE l.run_id = r.id AND l.source_kind = 'shared_pool')"
        "    <> r.shared_pool_cents"
        " OR (r.status = 'posted' AND (r.posted_by = '' OR r.posted_on = ''"
        "     OR r.posted_on < r.period_end"
        "     OR LOWER(r.posted_by) = LOWER(r.created_by)))"
        " OR (r.status = 'void' AND r.void_reason = '')",
        "charge runs reconcile lines, pool and posting",
        "{n} charge run(s) whose lines do not reconcile",
    ),
    fail(
        "stay_charge_runs",
        "stay_charge_run_overlap",
        "SELECT COUNT(*) AS n FROM stay_charge_runs a"
        " JOIN stay_charge_runs b ON b.property_id = a.property_id AND b.id > a.id"
        " WHERE a.status IN ('draft', 'posted') AND b.status IN ('draft', 'posted')"
        " AND a.period_start <= b.period_end AND b.period_start <= a.period_end",
        "live charge runs of one property never overlap",
        "{n} overlapping live charge run pair(s)",
    ),
    fail(
        "stay_charge_lines",
        "stay_charge_line_terms",
        "SELECT COUNT(*) AS n FROM stay_charge_lines"
        " WHERE source_kind NOT IN"
        "     ('changeover', 'damage_claim', 'term_contract', 'shared_pool')"
        " OR amount_cents < 0 OR source_code = ''",
        "charge lines carry possible sources and amounts",
        "{n} charge line(s) with impossible terms",
    ),
    fail(
        "stay_peak_plans",
        "stay_peak_terms",
        "SELECT COUNT(*) AS n FROM stay_peak_plans"
        " WHERE ends_on < starts_on OR expected_occupancy_bps < 1"
        " OR expected_occupancy_bps > 10000 OR sets_per_unit < 1"
        " OR extra_sets_bps < 0 OR extra_sets_bps > 10000"
        " OR (status IN ('approved', 'active', 'completed')"
        "     AND (approved_by = '' OR approved_on = ''"
        "          OR LOWER(approved_by) = LOWER(created_by)))",
        "peak plans carry possible terms and second-person approval",
        "{n} peak plan(s) with impossible terms or approval",
    ),
    fail(
        "stay_peak_plans",
        "stay_peak_overlap",
        "SELECT COUNT(*) AS n FROM stay_peak_plans a"
        " JOIN stay_peak_plans b ON b.property_id = a.property_id AND b.id > a.id"
        " WHERE a.status IN ('approved', 'active')"
        " AND b.status IN ('approved', 'active')"
        " AND a.starts_on <= b.ends_on AND b.starts_on <= a.ends_on",
        "approved peak plans of one property never overlap",
        "{n} overlapping approved peak plan pair(s)",
    ),
    warn(
        "stay_properties",
        "stay_properties_paused",
        "SELECT COUNT(*) AS n FROM stay_properties WHERE status = 'paused'",
        "no stay properties paused",
        "{n} stay property(ies) paused",
    ),
    warn(
        "stay_units",
        "stay_units_maintenance",
        "SELECT COUNT(*) AS n FROM stay_units WHERE status = 'maintenance'",
        "no stay units in maintenance",
        "{n} stay unit(s) in maintenance",
    ),
    warn(
        "stay_packs",
        "stay_packs_draft",
        "SELECT COUNT(*) AS n FROM stay_packs WHERE status = 'draft'",
        "no linen packs left in draft",
        "{n} linen pack(s) left in draft",
    ),
    warn(
        "stay_damage_claims",
        "stay_claims_reported",
        "SELECT COUNT(*) AS n FROM stay_damage_claims WHERE status = 'reported'",
        "no damage claims awaiting a decision",
        "{n} damage claim(s) awaiting a decision",
    ),
    warn(
        "stay_charge_runs",
        "stay_charge_runs_draft",
        "SELECT COUNT(*) AS n FROM stay_charge_runs WHERE status = 'draft'",
        "no charge runs left in draft",
        "{n} charge run(s) left in draft",
    ),
)


def stay_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
