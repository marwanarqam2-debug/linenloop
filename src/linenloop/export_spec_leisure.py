"""Leisure & sport tables. Composed into the snapshot spec (export v62).

Parents before children so import satisfies foreign keys: venues
and zones, fixtures, gym chains with sites, tiers and
memberships, towel programmes with exchange points and counts,
spa treatments and sessions, turnaround jobs, charge runs and
lines, season passes and admissions, peak plans and days. Every
column travels -- frozen demand, loss rates, penalties and
allocated cents are the programme record, and the counts beneath
them travel too so every number can be recomputed after import.
Member and holder references are coded strings, not personal
data, and there are no credentials in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "leisure_venues": column_tuple(
        "id code name venue_kind city capacity hospitality_capacity changing_rooms "
        "status created_by created_at"
    ),
    "leisure_venue_zones": column_tuple("id venue_id name capacity towel_points"),
    "leisure_fixtures": column_tuple(
        "id code venue_id name fixture_kind starts_at ends_at expected_attendance "
        "actual_attendance towels_per_attendee_bps demand_towels status created_by created_at"
    ),
    "leisure_gym_chains": column_tuple("id code name region status created_by created_at"),
    "leisure_gym_sites": column_tuple(
        "id code chain_id name city member_capacity towel_points status created_by created_at"
    ),
    "leisure_membership_tiers": column_tuple(
        "id code chain_id name monthly_fee_cents towel_allowance guest_passes freeze_days "
        "status created_by created_at"
    ),
    "leisure_memberships": column_tuple(
        "id code site_id tier_id member_ref started_on ends_on monthly_fee_cents "
        "status created_by created_at"
    ),
    "leisure_towel_programmes": column_tuple(
        "id code name venue_id gym_site_id item_kind par_level exchange_fee_cents "
        "loss_fee_cents max_loss_bps status created_by created_at"
    ),
    "leisure_exchange_points": column_tuple("id programme_id name par_level"),
    "leisure_towel_counts": column_tuple(
        "id code programme_id counted_on issued_count returned_count damaged_count "
        "lost_count loss_bps exchange_charge_cents loss_charge_cents total_charge_cents "
        "exceeds_limit status created_by created_at"
    ),
    "leisure_spa_treatments": column_tuple(
        "id code venue_id name duration_minutes price_cents linen_fee_cents "
        "towels_per_session robes_per_session sheets_per_session status created_by created_at"
    ),
    "leisure_spa_sessions": column_tuple(
        "id code treatment_id session_on session_count towels_used robes_used sheets_used "
        "linen_charge_cents status created_by created_at"
    ),
    "leisure_turnaround_jobs": column_tuple(
        "id code venue_id fixture_id collected_at due_at returned_at pieces weight_grams "
        "value_cents penalty_bps_per_hour turnaround_minutes late_minutes penalty_cents "
        "status created_by created_at"
    ),
    "leisure_charge_runs": column_tuple(
        "id code period_start period_end driver_kind pool_cents driver_total "
        "allocated_cents status finalised_by finalised_on created_by created_at"
    ),
    "leisure_charge_lines": column_tuple(
        "id run_id subject_kind subject_code driver_qty share_bps allocated_cents"
    ),
    "leisure_season_passes": column_tuple(
        "id code venue_id holder_ref season_label starts_on ends_on price_cents "
        "included_fixtures used_count status created_by created_at"
    ),
    "leisure_pass_admissions": column_tuple("id pass_id fixture_id admitted_on"),
    "leisure_peak_plans": column_tuple(
        "id code venue_id name period_start period_end baseline_daily_towels "
        "peak_multiplier_bps buffer_bps required_stock planned_stock shortfall status "
        "approved_by approved_on created_by created_at"
    ),
    "leisure_peak_days": column_tuple(
        "id plan_id plan_on expected_visitors towels_per_visitor_bps expected_towels"
    ),
}
