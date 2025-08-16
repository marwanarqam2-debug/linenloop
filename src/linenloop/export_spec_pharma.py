"""Pharma tables. Composed into the snapshot spec (export v55).

Parents before children so import satisfies foreign keys: grades,
programmes and their garment lines, qualifications and attempts,
batches, dose records and test results, CAPA actions (investigations
and deviations link to them), investigations, protocols and steps,
then deviations. Every column travels -- dose, results and release
stamps are the evidence, and operator/assessor/lab fields are
synthetic codes, so there are no credentials to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "pharma_cleanroom_grades": column_tuple(
        "id code name system class_label particle_05_limit particle_5_limit "
        "microbial_limit_cfu air_changes_per_hour status created_by created_at"
    ),
    "pharma_programmes": column_tuple(
        "id code name customer_id plant_id grade_id change_frequency "
        "max_wear_minutes changes_per_shift sterile_required price_per_set_cents "
        "effective_from effective_to status created_by created_at"
    ),
    "pharma_programme_garments": column_tuple("id programme_id item_id role quantity_per_set"),
    "pharma_gowning_qualifications": column_tuple(
        "id code operator_code programme_id grade_id required_passes "
        "consecutive_passes attempt_count qualified_on expires_on status "
        "created_by created_at"
    ),
    "pharma_gowning_attempts": column_tuple(
        "id qualification_id attempted_on result particle_count assessor_code created_by created_at"
    ),
    "pharma_sterilisation_batches": column_tuple(
        "id code programme_id plant_id method quantity_sets unit_price_cents "
        "total_cents min_dose_deci_kgy max_dose_deci_kgy required_dosimeters "
        "shelf_life_days planned_on processed_on processed_by submitted_on "
        "submitted_by released_on released_by sterile_expiry_on reject_reason "
        "status created_by created_at"
    ),
    "pharma_dose_records": column_tuple(
        "id batch_id dosimeter_code position dose_deci_kgy recorded_by created_at"
    ),
    "pharma_test_results": column_tuple(
        "id code batch_id test_kind sample_code result_value limit_value "
        "alert_bps alert outcome tested_on lab_code status invalidated_by "
        "invalidated_on invalidate_reason created_by created_at"
    ),
    "pharma_capa_actions": column_tuple(
        "id code title owner_code due_on status completed_on completed_by "
        "verified_on verified_by created_by created_at"
    ),
    "pharma_oos_investigations": column_tuple(
        "id code test_result_id batch_id opened_on opened_by root_cause "
        "disposition status closed_on closed_by capa_id created_by created_at"
    ),
    "pharma_validation_protocols": column_tuple(
        "id code name protocol_kind plant_id programme_id equipment_code status "
        "approved_on approved_by completed_on created_by created_at"
    ),
    "pharma_validation_steps": column_tuple(
        "id protocol_id sequence description expected actual result executed_by executed_on"
    ),
    "pharma_deviations": column_tuple(
        "id code source_kind batch_id protocol_id severity description status "
        "opened_on opened_by closed_on closed_by capa_id created_by created_at"
    ),
}
