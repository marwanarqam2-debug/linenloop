"""Food-and-beverage tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: groups
before memberships and billing, programmes before their lines,
service days, soil and loss, audits before items and actions (the
self-referencing parent audit is created earlier in id order by
construction, since a re-audit follows its parent).
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "restaurant_groups": column_tuple(
        "id code name billing_customer_id fixed_fee_cents status actor created_at"
    ),
    "restaurant_group_sites": column_tuple(
        "id group_id customer_id site_id share_bps status joined_on left_on actor created_at"
    ),
    "fb_programmes": column_tuple(
        "id code customer_id site_id contract_id name service_style covers_per_day"
        " par_days service_weekdays starts_on ends_on status actor created_at"
    ),
    "fb_programme_lines": column_tuple(
        "id programme_id item_id role pieces_per_cover_milli buffer_bps wash_program_override"
    ),
    "fb_service_days": column_tuple(
        "id code programme_id service_on covers_expected covers_actual"
        " expected_table_pieces sets_issued returned_soiled returned_clean"
        " missing_pieces status actor created_at"
    ),
    "chef_assignments": column_tuple(
        "id code customer_id site_id wearer_id item_id programme_id chef_role"
        " size_label sets exchange_cycle_days personalisation starts_on status"
        " actor created_at"
    ),
    "chef_exchanges": column_tuple(
        "id assignment_id exchanged_on sets_returned_soiled sets_issued_clean"
        " missing_sets missing_charge_cents actor created_at"
    ),
    "hygiene_audits": column_tuple(
        "id code customer_id site_id programme_id parent_audit_id auditor"
        " scheduled_on started_on completed_on pass_threshold_bps score_bps"
        " outcome status actor created_at"
    ),
    "hygiene_audit_items": column_tuple(
        "id audit_id category label max_points critical score_points evidence"
    ),
    "hygiene_actions": column_tuple(
        "id audit_id description owner due_on severity status closed_on actor created_at"
    ),
    "soil_assessments": column_tuple(
        "id code programme_id item_id assessed_on pieces soil_score grade"
        " wash_program chemical_ml_per_piece surcharge_bps surcharge_cents status"
        " actor created_at"
    ),
    "fb_loss_events": column_tuple(
        "id code programme_id item_id kind quantity occurred_on discovered_on"
        " unit_replacement_cents charge_bps charge_cents resolution_note status"
        " actor created_at"
    ),
    "fb_menu_seasons": column_tuple(
        "id code programme_id name menu_style starts_on ends_on"
        " covers_multiplier_bps status actor created_at"
    ),
    "fb_menu_season_lines": column_tuple("id season_id item_id multiplier_bps"),
    "fb_billing_runs": column_tuple(
        "id code group_id period_start period_end discount_bps usage_cents"
        " discount_cents fixed_fee_cents total_cents status actor created_at"
    ),
    "fb_billing_lines": column_tuple(
        "id run_id customer_id site_id share_bps usage_cents discount_cents"
        " fixed_fee_cents total_cents"
    ),
}
