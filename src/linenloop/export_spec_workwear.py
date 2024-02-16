"""Workwear tables. Composed into the snapshot spec.

Parents before children so import satisfies the foreign keys:
categories before requirements/assets, assets and wearers before
issues, specs before orders, banks before lockers, rounds before
their lines, models before scenarios. No table here holds a
credential; locker key references are operator labels for physical
keys, not access codes.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "ppe_categories": column_tuple(
        "id code name body_area standard_ref inspection_interval_days max_service_days "
        "requires_fit_test status created_by created_at "
    ),
    "ppe_requirements": column_tuple(
        "id code customer_id site_id contract_id category_id department min_quantity "
        "effective_from effective_to status created_by created_at "
    ),
    "ppe_assets": column_tuple(
        "id code category_id item_id piece_id serial size_label manufactured_on "
        "expires_on next_inspection_on status condition_note created_by created_at "
    ),
    "ppe_issues": column_tuple(
        "id code asset_id wearer_id issued_on due_back_on returned_on return_condition "
        "status issued_by created_at "
    ),
    "ppe_inspections": column_tuple(
        "id code asset_id inspector_staff_id inspected_on result next_due_on defect "
        "notes actor created_at "
    ),
    "ppe_fit_tests": column_tuple(
        "id code wearer_id category_id tester_staff_id tested_on expires_on result "
        "method notes actor created_at "
    ),
    "ppe_escalations": column_tuple(
        "id code wearer_id category_id requirement_id reason_kind severity status "
        "opened_on due_on assigned_staff_id acknowledged_by resolved_on resolution "
        "created_by created_at "
    ),
    "personalisation_specs": column_tuple(
        "id code customer_id name method placement width_mm height_mm colours max_chars "
        "setup_cents unit_cents status created_by approved_by created_at "
    ),
    "personalisation_orders": column_tuple(
        "id code spec_id customer_id item_id contract_id logo_ref due_on status "
        "total_cents requested_by approved_by decision_reason completed_on created_at "
    ),
    "personalisation_order_lines": column_tuple(
        "id order_id piece_id wearer_id text_content quantity"
    ),
    "locker_banks": column_tuple(
        "id code customer_id site_id name location status created_by created_at"
    ),
    "lockers": column_tuple(
        "id code bank_id label compartment_kind capacity_pieces status created_at"
    ),
    "locker_assignments": column_tuple(
        "id code locker_id wearer_id assigned_on released_on key_ref status assigned_by created_at "
    ),
    "collection_rounds": column_tuple(
        "id code customer_id site_id collector_staff_id scheduled_on status "
        "completed_on created_by created_at "
    ),
    "collection_round_lines": column_tuple(
        "id round_id locker_id kind planned_pieces actual_pieces status note"
    ),
    "cost_models": column_tuple(
        "id code customer_id contract_id name wearers sets_per_wearer "
        "washes_per_week_milli horizon_weeks garment_purchase_cents garment_life_washes "
        "home_water_cents home_energy_cents home_detergent_cents home_machine_cents "
        "home_labour_minutes home_labour_rate_cents home_admin_cents_per_week "
        "rental_cents_per_set_week delivery_cents_per_week replacement_cents "
        "loss_bps_per_year status created_by created_at "
    ),
    "cost_scenarios": column_tuple(
        "id code model_id label overrides home_total_cents rental_total_cents winner "
        "saving_cents actor created_at "
    ),
}
