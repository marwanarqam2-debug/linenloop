"""Platform tables. Composed into the snapshot spec.

Manifests, mappings, job definitions, run histories, change sets
and diagnostics bundles travel with an export: restoring into a
fresh database should not silently unregister every plugin or
forget which imports half-failed. Parents are declared before
children so import satisfies the foreign keys. No table here
holds a credential or executable code, by design (see
``migrations_platform``), so the snapshot gains no new secret
material from this round.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "plugins": column_tuple(
        "id code name version api_version publisher description manifest "
        "manifest_sha256 capabilities permissions hooks status registered_by created_at "
        "updated_at enabled_at disabled_at "
    ),
    "plugin_lifecycle_events": column_tuple(
        "id plugin_id action from_status to_status actor reason created_at"
    ),
    "plugin_hook_runs": column_tuple(
        "id plugin_id hook_name event_kind transform input_sha256 output status error "
        "actor created_at "
    ),
    "connectors": column_tuple(
        "id code name target_entity source_format mapping description status created_by "
        "created_at updated_at "
    ),
    "connector_runs": column_tuple(
        "id code connector_id mode source_name source_sha256 status rows_total rows_ok "
        "rows_failed summary actor started_at finished_at "
    ),
    "connector_row_errors": column_tuple("id run_id row_number field message"),
    "jobs": column_tuple(
        "id code name handler_kind params schedule status max_attempts backoff_seconds "
        "overlap_policy next_run_at last_run_at created_by created_at updated_at "
    ),
    "job_runs": column_tuple(
        "id code job_id scheduled_for idempotency_key status attempt available_at "
        "started_at finished_at locked_by lock_expires_at result error actor created_at "
    ),
    "config_exports": column_tuple(
        "id code tenant_code format_version document document_sha256 actor created_at"
    ),
    "config_change_sets": column_tuple(
        "id code tenant_code document document_sha256 base_sha256 status summary actor "
        "created_at applied_at applied_by "
    ),
    "config_change_items": column_tuple(
        "id change_set_id section entity_key action before_value after_value reason"
    ),
    "diagnostics_bundles": column_tuple(
        "id code health_status document document_sha256 redaction_count actor created_at "
    ),
}
