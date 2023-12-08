"""Textile tables. Composed into the snapshot spec (export v32).

Specs, programmes, checks, lab results, assessments and proposals
travel with an export: restoring into a fresh database must not lose
the engineering record behind why a programme was cleared for a cloth
or why a design changed. Parents precede children; references to
``items``, ``wash_batches``, ``pieces`` and ``repair_orders`` point at
core tables exported earlier.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "textile_specs": column_tuple(
        "id code item_id version status weave gsm thread_count max_temp_c ph_min_tenths "
        "ph_max_tenths chlorine_allowed peroxide_allowed max_alkali_ml_per_kg "
        "max_duration_minutes mechanical_limit max_shrinkage_bps "
        "min_colourfastness_tenths min_tensile_newtons expected_life_washes "
        "effective_from effective_to approved_by approved_on notes actor created_at "
    ),
    "textile_spec_fibres": column_tuple("id spec_id fibre percent_bps"),
    "textile_spec_finishes": column_tuple("id spec_id finish"),
    "textile_programmes": column_tuple(
        "id code name wash_program temp_c ph_tenths duration_minutes mechanical_action "
        "status actor created_at "
    ),
    "textile_programme_chemicals": column_tuple("id programme_id chemical_kind dose_ml_per_kg"),
    "textile_compatibility_checks": column_tuple(
        "id code spec_id programme_id verdict violation_count worst_severity checked_on "
        "actor created_at "
    ),
    "textile_compatibility_violations": column_tuple(
        "id check_id rule severity observed_value limit_value detail"
    ),
    "textile_lab_tests": column_tuple(
        "id code spec_id batch_id test_kind tested_on sample_size shrinkage_warp_bps "
        "shrinkage_weft_bps colourfastness_tenths tensile_newtons measured_gsm verdict "
        "headroom lab notes actor created_at "
    ),
    "textile_repair_assessments": column_tuple(
        "id code item_id piece_id repair_order_id age_washes expected_life_washes "
        "remaining_washes repair_cost_cents replacement_cents discount_bps "
        "washes_per_year npv_repair_cents npv_replace_cents saving_cents recommendation "
        "assessed_on actor created_at "
    ),
    "textile_design_proposals": column_tuple(
        "id code item_id spec_id title failure_mode status baseline_rate_bps "
        "target_rate_bps measured_rate_bps outcome owner implemented_on measured_on "
        "notes actor created_at "
    ),
    "textile_proposal_evidence": column_tuple(
        "id proposal_id source_kind source_code quantity observed_on actor created_at"
    ),
}
