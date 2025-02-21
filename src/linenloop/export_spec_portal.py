"""Portal tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: accounts
and their site grants first, then ordering rules and their lines,
stock counts, orders and their lines, approval policies, steps and
delegations, usage snapshots and lines, SLA packs and lines, and
finally notification preferences and the queued-notification log.
There are no credentials to exclude -- the portal records
attribution, not authentication -- so every column travels.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "portal_accounts": column_tuple(
        "id code customer_id site_id display_name email role status "
        "invited_by created_at status_changed_on"
    ),
    "portal_site_grants": column_tuple(
        "id account_id site_id access status granted_by created_at revoked_by revoked_on"
    ),
    "portal_order_rules": column_tuple(
        "id code customer_id site_id contract_id order_weekdays window_start "
        "window_end cutoff_time lead_days min_total_pieces max_total_pieces "
        "min_line_qty max_line_qty pack_multiple effective_from effective_to "
        "status created_by created_at"
    ),
    "portal_rule_lines": column_tuple(
        "id rule_id item_id min_qty max_qty pack_multiple par_override"
    ),
    "portal_stock_counts": column_tuple(
        "id code account_id customer_id site_id item_id on_hand counted_on created_at"
    ),
    "portal_orders": column_tuple(
        "id code account_id customer_id site_id contract_id rule_id placed_at "
        "delivery_on status total_pieces total_cents auto_approved submitted_on "
        "decided_on cancel_reason created_at"
    ),
    "portal_order_lines": column_tuple(
        "id order_id item_id quantity unit_cents amount_cents par_level on_hand suggested_qty"
    ),
    "portal_approval_policies": column_tuple(
        "id code customer_id site_id threshold_cents threshold_pieces "
        "required_role levels escalation_hours effective_from effective_to "
        "status created_by created_at"
    ),
    "portal_approval_steps": column_tuple(
        "id order_id level required_role status due_on decided_by_account_id "
        "delegated_from_account_id decided_on note escalated_on"
    ),
    "portal_delegations": column_tuple(
        "id code from_account_id to_account_id customer_id valid_from valid_to "
        "max_cents reason status created_by created_at revoked_by revoked_on"
    ),
    "portal_usage_snapshots": column_tuple(
        "id code customer_id site_id period_start period_end deliveries "
        "planned_pieces delivered_pieces collected_pieces shortage_pieces "
        "value_cents reconciled generated_by created_at"
    ),
    "portal_usage_lines": column_tuple(
        "id snapshot_id dimension dimension_key deliveries planned_pieces "
        "delivered_pieces collected_pieces shortage_pieces value_cents"
    ),
    "portal_sla_packs": column_tuple(
        "id code customer_id site_id period_start period_end status deliveries "
        "on_time in_full otif otif_bps target_bps meets_target planned_pieces "
        "delivered_pieces shortage_pieces short_lines credits_count "
        "credits_cents credits_applied_cents generated_by created_at "
        "published_by published_on"
    ),
    "portal_sla_lines": column_tuple(
        "id pack_id delivery_id delivery_code site_code scheduled_on "
        "completed_on on_time in_full planned_pieces delivered_pieces shortage_pieces"
    ),
    "portal_notification_prefs": column_tuple(
        "id account_id event_kind channel enabled digest quiet_start quiet_end "
        "updated_by updated_at"
    ),
    "portal_notifications": column_tuple(
        "id code account_id customer_id event_kind channel subject "
        "reference_code status suppress_reason queued_on created_by created_at"
    ),
}
