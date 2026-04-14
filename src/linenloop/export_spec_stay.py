"""Stay tables. Composed into the snapshot spec (export v66).

Parents before children so import satisfies foreign keys:
properties, then units, packs with their lines and seasons;
bookings and changeovers; term contracts and damage claims;
charge runs with their lines; peak plans last. Every column
travels -- quoted peak uplifts, replacement snapshots, decided
and settled stamps are the charging record, and a snapshot that
dropped them could not prove what a guest was charged or why.
Guests and residents travel as the coded references they are;
no personal record exists in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "stay_properties": column_tuple(
        "id code name kind customer_id checkin_time checkout_time status created_by created_at"
    ),
    "stay_units": column_tuple(
        "id code property_id name unit_kind sleeps bedrooms bathrooms "
        "floor_label accessible status created_by created_at"
    ),
    "stay_packs": column_tuple(
        "id code name unit_kind par_sets price_cents status approved_by "
        "approved_on created_by created_at"
    ),
    "stay_pack_lines": column_tuple("id pack_id item_id qty_per_set replacement_cents"),
    "stay_seasons": column_tuple(
        "id code property_id name opens_on closes_on peak_bps status created_by created_at"
    ),
    "stay_bookings": column_tuple(
        "id code unit_id guest_ref party_size arrives_on departs_on channel "
        "status checked_in_on checked_out_on created_by created_at"
    ),
    "stay_changeovers": column_tuple(
        "id code unit_id booking_id pack_id kind scheduled_on window_start "
        "window_end crew_code sets_required quoted_charge_cents peak_bps "
        "status actual_sets completed_on created_by created_at"
    ),
    "stay_term_contracts": column_tuple(
        "id code unit_id resident_ref guarantor_ref starts_on ends_on weeks "
        "weekly_charge_cents total_charge_cents deposit_cents status "
        "move_in_on move_out_on created_by created_at"
    ),
    "stay_damage_claims": column_tuple(
        "id code unit_id booking_id term_contract_id item_id description "
        "quantity unit_charge_cents total_cents status decided_by decided_on "
        "settled_by settled_on created_by created_at"
    ),
    "stay_charge_runs": column_tuple(
        "id code property_id period_start period_end shared_pool_cents "
        "total_cents line_count status posted_by posted_on void_reason "
        "created_by created_at"
    ),
    "stay_charge_lines": column_tuple(
        "id run_id unit_id source_kind source_code description amount_cents"
    ),
    "stay_peak_plans": column_tuple(
        "id code property_id name starts_on ends_on expected_occupancy_bps "
        "sets_per_unit extra_sets_bps status approved_by approved_on "
        "created_by created_at"
    ),
}
