"""Depot tables. Composed into the snapshot spec (export v59).

Parents before children so import satisfies foreign keys: depots
and shift patterns, uniform programmes with their lines and
issues, cold-chain programmes with garments, rotations and
inspections, agency kits with lines and issues, welfare services
and counts, peak plans with lines, then charge runs with lines.
Every column travels -- issue, inspection and settlement history
are the record, and there are no credentials in this round to
exclude. Worker, agency and garment references are coded strings,
so these tables import without depending on the people records
they name.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "depot_sites": column_tuple(
        "id code name kind region dock_doors yard_bays locker_count "
        "shower_count status created_by created_at"
    ),
    "depot_shift_patterns": column_tuple(
        "id code depot_id name kind starts_at ends_at shift_minutes weekdays "
        "headcount sets_per_person status created_by created_at"
    ),
    "depot_uniform_programmes": column_tuple(
        "id code depot_id role_kind name sets_per_person wash_cycle_days "
        "garments_per_set weekly_set_charge_cents replacement_set_cents "
        "status created_by created_at"
    ),
    "depot_uniform_lines": column_tuple(
        "id programme_id garment_code garment_name qty_per_set "
        "weekly_unit_charge_cents replacement_unit_cents"
    ),
    "depot_uniform_issues": column_tuple(
        "id code programme_id worker_code worker_name size_code sets_issued "
        "returned_sets lost_sets issued_on due_back_on charge_cents "
        "loss_charge_cents waived_cents net_loss_cents status issued_by "
        "closed_by closed_on created_by created_at"
    ),
    "depot_cold_programmes": column_tuple(
        "id code depot_id name zone_kind temp_min_deci_c temp_max_deci_c "
        "required_clo_milli total_clo_milli rotation_minutes rest_minutes "
        "inspection_interval_days max_fail_bps weekly_charge_cents status "
        "created_by created_at"
    ),
    "depot_cold_garments": column_tuple(
        "id programme_id garment_code garment_name clo_milli qty_per_wearer replacement_cents"
    ),
    "depot_cold_rotations": column_tuple(
        "id code programme_id worker_code shift_on cycles exposure_minutes "
        "rest_minutes allowed_exposure_minutes required_rest_minutes "
        "excess_minutes rest_shortfall_minutes result status recorded_by "
        "created_by created_at"
    ),
    "depot_cold_inspections": column_tuple(
        "id code programme_id inspected_on sample_count failed_count fail_bps "
        "result next_due_on status inspected_by created_by created_at"
    ),
    "depot_agency_kits": column_tuple(
        "id code depot_id agency_code role_kind name stock_count deposit_cents "
        "garments_per_kit kit_charge_cents replacement_total_cents status "
        "created_by created_at"
    ),
    "depot_agency_kit_lines": column_tuple(
        "id kit_id garment_code garment_name qty unit_charge_cents replacement_unit_cents"
    ),
    "depot_agency_issues": column_tuple(
        "id code kit_id worker_code worker_name agency_code starts_on ends_on "
        "returned_on returned_garments missing_garments charge_cents "
        "deposit_cents missing_charge_cents deposit_applied_cents "
        "refund_cents balance_cents waived_cents net_balance_cents status "
        "issued_by closed_by closed_on created_by created_at"
    ),
    "depot_welfare_services": column_tuple(
        "id code depot_id service_kind name towel_stock towel_par "
        "weekly_charge_cents replacement_cents wash_cycle_days status "
        "created_by created_at"
    ),
    "depot_welfare_counts": column_tuple(
        "id code service_id counted_on clean_count soiled_count in_use_count "
        "accounted_count missing_count missing_charge_cents replenish_count "
        "result status counted_by created_by created_at"
    ),
    "depot_peak_plans": column_tuple(
        "id code depot_id kit_id name period_start period_end base_headcount "
        "peak_headcount uplift_bps sets_per_person worker_weeks peak_workers "
        "total_sets total_charge_cents status confirmed_by confirmed_on "
        "created_by created_at"
    ),
    "depot_peak_lines": column_tuple(
        "id plan_id week_start agency_workers sets_needed charge_cents"
    ),
    "depot_charge_runs": column_tuple(
        "id code name period_start period_end total_cents status finalised_by "
        "finalised_on created_by created_at"
    ),
    "depot_charge_lines": column_tuple(
        "id run_id depot_id depot_code weight share_bps amount_cents"
    ),
}
