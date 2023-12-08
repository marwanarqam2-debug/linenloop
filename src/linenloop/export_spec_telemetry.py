"""Telemetry tables. Composed into the snapshot spec by export_spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "meters": column_tuple("id code plant_id machine_id kind unit status created_at"),
    "meter_readings": column_tuple("id meter_id read_at cumulative_milli actor note created_at"),
    "utility_rates": column_tuple("id kind plant_id millicents_per_unit effective_from created_at"),
    "batch_metering": column_tuple(
        "id batch_id meter_id kind quantity_milli cost_cents source actor created_at"
    ),
    "load_plans": column_tuple("id code plant_id planned_for status created_at"),
    "load_plan_loads": column_tuple(
        "id plan_id machine_id sequence program weight_grams utilisation_percent"
    ),
    "load_plan_jobs": column_tuple("load_id job_code weight_grams"),
    "kpi_snapshots": column_tuple("id code period_start period_end metrics actor created_at"),
}
