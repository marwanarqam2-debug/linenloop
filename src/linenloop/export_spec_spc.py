"""SPC tables. Composed into the snapshot spec (export v61).

Parents before children so import satisfies foreign keys:
gauges and their calibration certificates, charts with subgroups,
readings and signals, capability studies and their readings,
gauge R&R and bias studies with their readings, supplier audits
with sections, scorecards, then nonconformance records. Every
column travels -- frozen limits, stored indices and verdicts are
the quality record, and the readings beneath them travel too so
every number can be recomputed after import. There are no
credentials in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "spc_gauges": column_tuple(
        "id code name gauge_kind serial_no resolution_milli tolerance_milli "
        "status created_by created_at"
    ),
    "spc_calibrations": column_tuple(
        "id code gauge_id cert_no lab calibrated_on due_on as_found_error_milli "
        "as_left_error_milli uncertainty_milli result cost_cents msa_study_code "
        "status created_by created_at"
    ),
    "spc_charts": column_tuple(
        "id code name process_code characteristic unit chart_kind subgroup_size "
        "gauge_id has_spec lsl_milli usl_milli target_milli center_milli sigma_milli "
        "sigma_mean_milli ucl_milli lcl_milli center_bps baseline_subgroups "
        "baseline_defects baseline_inspected status frozen_on frozen_by "
        "created_by created_at"
    ),
    "spc_subgroups": column_tuple(
        "id chart_id seq taken_on phase sample_count sum_milli mean_milli "
        "range_milli defects defect_bps signal_count"
    ),
    "spc_subgroup_readings": column_tuple("id subgroup_id position value_milli"),
    "spc_signals": column_tuple("id chart_id subgroup_id rule side detail"),
    "spc_capability_studies": column_tuple(
        "id code name chart_id process_code lsl_milli usl_milli sample_count "
        "subgroup_count mean_milli sigma_within_milli sigma_overall_milli cp_milli "
        "cpu_milli cpl_milli cpk_milli pp_milli ppk_milli observed_ppm verdict "
        "status studied_on studied_by approved_by approved_on created_by created_at"
    ),
    "spc_capability_readings": column_tuple("id study_id subgroup_no position value_milli"),
    "spc_msa_studies": column_tuple(
        "id code name gauge_id characteristic tolerance_milli part_count "
        "operator_count trial_count ev_milli av_milli grr_milli pv_milli tv_milli "
        "grr_bps grr_tolerance_bps ndc verdict status studied_on analysed_by "
        "analysed_on approved_by approved_on created_by created_at"
    ),
    "spc_msa_readings": column_tuple("id study_id part_no operator_code trial_no value_milli"),
    "spc_bias_studies": column_tuple(
        "id code name gauge_id characteristic tolerance_milli level_count "
        "reading_count slope_bps intercept_milli max_abs_bias_milli max_bias_bps "
        "linearity_milli linearity_bps verdict status studied_on analysed_by "
        "analysed_on created_by created_at"
    ),
    "spc_bias_readings": column_tuple("id study_id reference_milli trial_no value_milli"),
    "spc_supplier_audits": column_tuple(
        "id code supplier_code audit_kind auditor audited_on score_bps grade "
        "critical_count major_count minor_count status corrective_action "
        "closed_by closed_on created_by created_at"
    ),
    "spc_audit_sections": column_tuple("id audit_id section earned_points possible_points"),
    "spc_scorecards": column_tuple(
        "id code supplier_code period_start period_end lots_received lots_rejected "
        "units_received defects ppm quality_bps deliveries deliveries_on_time "
        "delivery_bps audit_code audit_bps composite_bps grade cost_cents status "
        "finalised_by finalised_on created_by created_at"
    ),
    "spc_ncrs": column_tuple(
        "id code source supplier_code process_code category severity qty_affected "
        "cost_cents status opened_on owner due_on root_cause closed_by closed_on "
        "created_by created_at"
    ),
}
