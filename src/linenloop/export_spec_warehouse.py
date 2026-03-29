"""Warehouse tables. Composed into the snapshot spec (export v65).

Parents before children so import satisfies foreign keys: targets,
jobs with their column mappings, then the run ledger (payloads and
checksums travel, so what was shipped stays provable after
import); dimensions, metrics with their dimension links and usage;
contracts, schema versions with columns and classified changes,
SLA checks, then breaches. Every column travels -- watermarks,
fingerprints and breach observations are the governance record.
There are no credentials in this round to exclude: destinations
are names, not connection strings.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "warehouse_targets": column_tuple(
        "id code name target_kind format destination owner retention_days "
        "status created_by created_at"
    ),
    "warehouse_jobs": column_tuple(
        "id code name target_id dataset load_mode watermark_column watermark_value "
        "max_retries owner status created_by created_at"
    ),
    "warehouse_job_columns": column_tuple(
        "id job_id position source_column target_column source_type target_type "
        "coercion nullable default_value"
    ),
    "warehouse_runs": column_tuple(
        "id code job_id attempt retry_of_id status started_on finished_on "
        "row_count byte_count checksum watermark_from watermark_to payload "
        "error_text created_by created_at"
    ),
    "warehouse_dimensions": column_tuple(
        "id code name dataset column_name hierarchy_level owner status created_by created_at"
    ),
    "warehouse_metrics": column_tuple(
        "id code name dataset formula_kind measure denominator_measure unit owner "
        "description version status certified_by certified_on created_by created_at"
    ),
    "warehouse_metric_dimensions": column_tuple("id metric_id dimension_id"),
    "warehouse_metric_usage": column_tuple(
        "id metric_id consumer used_on query_count rows_returned"
    ),
    "warehouse_contracts": column_tuple(
        "id code name producer consumer dataset freshness_sla_hours "
        "completeness_min_bps owner status created_by created_at"
    ),
    "warehouse_contract_versions": column_tuple(
        "id code contract_id major minor status compatibility breaking_count "
        "nonbreaking_count fingerprint published_by published_on created_by created_at"
    ),
    "warehouse_contract_columns": column_tuple(
        "id version_id position column_name column_type nullable is_key"
    ),
    "warehouse_compatibility_changes": column_tuple(
        "id version_id column_name change_kind breaking detail"
    ),
    "warehouse_contract_checks": column_tuple(
        "id contract_id version_id checked_at last_delivery_at freshness_hours "
        "rows_expected rows_received completeness_bps verdict breach_count "
        "created_by created_at"
    ),
    "warehouse_breaches": column_tuple(
        "id code contract_id check_id kind observed_value threshold_value detail "
        "status detected_on acknowledged_by resolved_by resolved_on "
        "created_by created_at"
    ),
}
