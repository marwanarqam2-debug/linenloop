"""Factory tables. Composed into the snapshot spec (export v63).

Parents before children so import satisfies foreign keys: plants,
lines and shifts, programmes with their items, workers, lockers
with changeovers, garments and their issues, paint wash batches
with particle readings, ESD tests, repairs, charge runs with
their apportioned lines, then compliance audits with sections.
Every column travels -- verdicts, stored limits, wash counts and
apportioned cents are the compliance record, and the readings
beneath them travel too so every number can be recomputed after
import. Workers are coded references, so there is no personal
data in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "factory_plants": column_tuple("id code name plant_kind status created_by created_at"),
    "factory_lines": column_tuple(
        "id code plant_id name line_kind zone_class status created_by created_at"
    ),
    "factory_shifts": column_tuple(
        "id code plant_id name starts_at ends_at headcount status created_by created_at"
    ),
    "factory_programmes": column_tuple(
        "id code plant_id name role_code garment_kind sets_per_worker "
        "changes_per_week weekly_rate_cents paint_class requires_esd esd_min_ohms "
        "esd_max_ohms esd_interval_days status created_by created_at"
    ),
    "factory_programme_items": column_tuple(
        "id programme_id item_kind qty_per_set unit_rate_cents"
    ),
    "factory_workers": column_tuple(
        "id code plant_id line_id shift_id role_code size_code status created_by created_at"
    ),
    "factory_lockers": column_tuple(
        "id code plant_id zone capacity assigned_worker_id status created_by created_at"
    ),
    "factory_changeovers": column_tuple(
        "id locker_id worker_id kind changed_on garment_count created_by created_at"
    ),
    "factory_garments": column_tuple(
        "id code programme_id garment_kind size_code contamination_class esd_rated "
        "wash_count max_washes replacement_cents status created_by created_at"
    ),
    "factory_issues": column_tuple(
        "id code worker_id garment_id issued_on due_back_on returned_on "
        "condition_out condition_in charge_cents status created_by created_at"
    ),
    "factory_paint_batches": column_tuple(
        "id code plant_id line_id contamination_class garment_count particle_limit "
        "reading_count sum_particles max_particles wash_temp_c verdict washed_on "
        "status validated_by validated_on created_by created_at"
    ),
    "factory_paint_readings": column_tuple("id batch_id position particles"),
    "factory_esd_tests": column_tuple(
        "id code garment_id tested_on resistance_ohms min_ohms max_ohms verdict "
        "next_due_on tester status created_by created_at"
    ),
    "factory_repairs": column_tuple(
        "id code garment_id fault_kind opened_on repair_cents replacement_cents "
        "threshold_bps decision status approved_by approved_on completed_on "
        "created_by created_at"
    ),
    "factory_charge_runs": column_tuple(
        "id code plant_id period_start period_end weeks worker_count direct_cents "
        "pool_cents total_cents status finalised_by finalised_on created_by created_at"
    ),
    "factory_charge_lines": column_tuple(
        "id run_id line_id shift_id worker_count direct_cents shared_cents amount_cents"
    ),
    "factory_audits": column_tuple(
        "id code plant_id audit_kind auditor audited_on score_bps grade "
        "critical_count major_count minor_count status corrective_action "
        "closed_by closed_on created_by created_at"
    ),
    "factory_audit_sections": column_tuple("id audit_id section earned_points possible_points"),
}
