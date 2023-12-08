"""Customer-facing tables. Composed into the snapshot spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "notification_templates": column_tuple(
        "id code event_kind channel subject body status created_at"
    ),
    "notification_rules": column_tuple(
        "id code event_kind customer_id contact_role channel template_id lead_days "
        "status created_at "
    ),
    "notification_outbox": column_tuple(
        "id code rule_id event_kind customer_id contact_id recipient channel subject "
        "body entity entity_code status attempts queued_at sent_at failure_reason "
        "dedupe_key created_at "
    ),
    "generated_documents": column_tuple(
        "id code kind customer_id entity_code format title content content_hash actor created_at "
    ),
    "service_levels": column_tuple(
        "id code customer_id contract_id otif_target_bps credit_bps_per_point "
        "credit_cap_bps status created_at "
    ),
    "service_credits": column_tuple(
        "id code service_level_id customer_id period_start period_end otif_bps "
        "target_bps base_cents credit_cents status credit_note_code actor approved_by "
        "created_at "
    ),
    "cases": column_tuple(
        "id code customer_id site_id kind severity subject description status assignee "
        "opened_at first_response_due resolution_due first_responded_at resolved_at "
        "closed_at resolution root_cause delivery_id invoice_id actor created_at "
    ),
    "case_events": column_tuple("id case_id event_kind actor note created_at"),
}
