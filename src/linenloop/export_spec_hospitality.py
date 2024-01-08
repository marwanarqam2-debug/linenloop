"""Hospitality tables. Composed into the snapshot spec.

Forecasts, actuals, demand snapshots, event orders and bills,
towel pools and exchanges, season profiles and staffing plans
all travel with an export: restoring into a fresh database
should not forget what a property forecast, what an event still
owes in pieces, or how a season was staffed. Parents are
declared before children so import satisfies the foreign keys.
No table here holds a credential or personal data beyond the
actor names the audit trail already carries.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "occupancy_forecasts": column_tuple(
        "id code customer_id site_id plant_id name period_start period_end source "
        "confidence_bps status supersedes_id published_at published_by created_by "
        "created_at "
    ),
    "occupancy_forecast_lines": column_tuple(
        "id forecast_id room_type_id stay_date occupied_rooms arrivals departures "
        "guests changeover_bps "
    ),
    "occupancy_actuals": column_tuple(
        "id customer_id site_id room_type_id stay_date occupied_rooms arrivals "
        "departures guests source recorded_by created_at updated_at "
    ),
    "occupancy_actual_corrections": column_tuple(
        "id actual_id old_occupied_rooms new_occupied_rooms old_guests new_guests "
        "reason actor created_at "
    ),
    "occupancy_demand_runs": column_tuple(
        "id code forecast_id total_pieces total_weight_grams total_value_cents "
        "room_nights stay_dates created_by created_at "
    ),
    "occupancy_demand_lines": column_tuple(
        "id run_id stay_date item_id pieces weight_grams value_cents"
    ),
    "event_packages": column_tuple(
        "id code customer_id name kind base_price_cents min_guests max_guests "
        "setup_fee_cents teardown_fee_cents damage_fee_cents valid_from valid_to status "
        "created_by created_at "
    ),
    "event_package_lines": column_tuple(
        "id package_id item_id qty_per_guest_milli unit_price_cents spare_bps"
    ),
    "event_orders": column_tuple(
        "id code customer_id site_id plant_id contract_id package_id name kind venue "
        "event_date starts_at ends_at setup_at teardown_at guests base_price_cents "
        "setup_fee_cents teardown_fee_cents damage_fee_cents status "
        "cancellation_fee_cents cancelled_on cancel_reason created_by created_at "
    ),
    "event_order_lines": column_tuple(
        "id order_id item_id source quantity unit_price_cents replacement_cents "
        "delivered_qty returned_qty damaged_qty lost_qty "
    ),
    "event_tasks": column_tuple(
        "id code order_id kind scheduled_at crew_size status completed_at completed_by "
        "notes created_at "
    ),
    "event_bills": column_tuple(
        "id code order_id issued_on due_on subtotal_cents tax_bps tax_cents total_cents "
        "status issued_by paid_on payment_method void_reason created_at "
    ),
    "event_bill_lines": column_tuple(
        "id bill_id kind item_id description quantity unit_price_cents amount_cents"
    ),
    "towel_programmes": column_tuple(
        "id code customer_id site_id plant_id name kind max_loss_bps "
        "expected_daily_issues exchange_cadence_days starts_on ends_on status "
        "created_by created_at "
    ),
    "towel_pool_items": column_tuple(
        "id programme_id item_id allocated_qty min_clean clean_on_hand in_use "
        "soiled_awaiting in_laundry lost_total damaged_total issued_total "
        "returned_total "
    ),
    "towel_exchange_points": column_tuple(
        "id code programme_id name location_label capacity_pieces status opened_on created_at "
    ),
    "towel_exchanges": column_tuple(
        "id code point_id programme_id item_id exchanged_on clean_issued "
        "soiled_returned damaged_returned lost_reported guests_served actor created_at "
    ),
    "towel_replenishments": column_tuple(
        "id programme_id item_id kind quantity moved_on actor created_at"
    ),
    "towel_counts": column_tuple(
        "id code programme_id item_id counted_on counted_clean counted_in_use "
        "counted_soiled book_clean book_in_use book_soiled variance_pieces status "
        "recorded_by decided_by reason created_at "
    ),
    "season_profiles": column_tuple(
        "id code plant_id name kind starts_on ends_on demand_multiplier_bps status "
        "created_by created_at "
    ),
    "season_role_standards": column_tuple(
        "id profile_id role pieces_per_hour share_bps min_staff max_staff shift_minutes "
        "hourly_cost_cents "
    ),
    "staffing_plans": column_tuple(
        "id code profile_id plant_id period_start period_end base_pieces_per_day "
        "base_grams_per_day status created_by approved_by created_at "
    ),
    "staffing_plan_lines": column_tuple(
        "id plan_id plan_date role demand_pieces demand_grams occupancy_pieces "
        "event_pieces towel_pieces base_pieces required_minutes required_staff "
        "planned_staff unmet_staff rostered_staff rostered_minutes gap_staff cost_cents "
    ),
}
