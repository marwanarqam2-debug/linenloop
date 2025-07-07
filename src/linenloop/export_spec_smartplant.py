"""Smart-plant tables. Composed into the snapshot spec (export v52).

Parents before children so import satisfies foreign keys: sensors
and calibrations, import batches with their readings and failures,
rollups, alert rules and alerts, maintenance models, assessments
and work orders, then the twin nodes, links, snapshots and lines.
Readings travel with their raw and calibrated values, so a restored
database still reconciles batch counters, rollups and alerts
exactly; nothing is recomputed on restore.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "smartplant_sensors": column_tuple(
        "id code plant_id machine_id name kind unit location status "
        "sample_interval_seconds min_value_milli max_value_milli "
        "calibration_offset_milli calibration_gain_bps calibrated_on "
        "calibration_due_on installed_on created_by created_at"
    ),
    "smartplant_calibrations": column_tuple(
        "id sensor_id on_date reference_milli observed_milli corrected_milli "
        "drift_milli tolerance_milli result offset_before_milli "
        "offset_after_milli actor note created_at"
    ),
    "smartplant_import_batches": column_tuple(
        "id code source_name format status rows_total rows_imported "
        "rows_duplicate rows_failed rows_out_of_order actor created_at"
    ),
    "smartplant_readings": column_tuple(
        "id sensor_id batch_id observed_at raw_value_milli value_milli quality late created_at"
    ),
    "smartplant_import_failures": column_tuple(
        "id batch_id row_number error_code message raw_text"
    ),
    "smartplant_rollups": column_tuple(
        "id sensor_id bucket_kind bucket_start sample_count sum_milli "
        "min_milli max_milli mean_milli suspect_count built_by built_at"
    ),
    "smartplant_alert_rules": column_tuple(
        "id code sensor_id name comparator threshold_milli sustain_samples "
        "severity status created_by created_at"
    ),
    "smartplant_alerts": column_tuple(
        "id code rule_id sensor_id triggered_at value_milli threshold_milli "
        "severity status acknowledged_by acknowledged_at resolved_by "
        "resolved_at note created_at"
    ),
    "smartplant_maintenance_models": column_tuple(
        "id code machine_id sensor_id name kind direction threshold_milli "
        "window_samples rated_life_hours service_interval_hours "
        "warn_remaining_hours last_service_value_milli estimated_cost_cents "
        "status created_by created_at"
    ),
    "smartplant_assessments": column_tuple(
        "id code model_id assessed_at current_value_milli "
        "slope_milli_per_day sample_count risk_band remaining_hours "
        "predicted_crossing_at recommendation actor created_at"
    ),
    "smartplant_work_orders": column_tuple(
        "id code model_id machine_id title priority status due_on "
        "estimated_cost_cents actual_cost_cents generated_from source_ref "
        "created_by created_at completed_by completed_on note"
    ),
    "smartplant_twin_nodes": column_tuple(
        "id code plant_id name stage sequence rate_pieces_per_hour "
        "machines_count buffer_pieces status created_by created_at"
    ),
    "smartplant_twin_links": column_tuple(
        "id plant_id from_node_id to_node_id transfer_minutes share_bps created_by created_at"
    ),
    "smartplant_twin_snapshots": column_tuple(
        "id code plant_id taken_at demand_pieces_per_hour "
        "bottleneck_node_code effective_capacity_pph throughput_pph "
        "shortfall_pph utilisation_bps wip_pieces lead_time_minutes "
        "created_by created_at"
    ),
    "smartplant_twin_snapshot_lines": column_tuple(
        "id snapshot_id node_id capacity_pph utilisation_bps queue_pieces wait_minutes"
    ),
}
