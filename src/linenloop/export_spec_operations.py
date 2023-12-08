"""Operations tables. Composed into the snapshot spec by export_spec."""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "deliveries": column_tuple(
        "id code contract_id scheduled_on route_name driver plant_id status created_at"
    ),
    "delivery_lines": column_tuple(
        "delivery_id item_id kind quantity_planned quantity_actual quantity_damaged"
    ),
    "routes": column_tuple(
        "id code name scheduled_on vehicle_id driver depot_latitude depot_longitude "
        "status created_at "
    ),
    "route_stops": column_tuple("id route_id delivery_id sequence status notes"),
    "wash_batches": column_tuple(
        "id code program machine capacity_grams plant_id machine_id status created_at finished_at "
    ),
    "wash_lines": column_tuple("batch_id item_id quantity"),
    "stock_movements": column_tuple(
        "id item_id from_location to_location customer_id quantity reason actor "
        "created_at from_plant_id to_plant_id "
    ),
    "transfers": column_tuple(
        "id code from_plant_id to_plant_id status scheduled_on driver notes "
        "dispatched_at received_at created_at "
    ),
    "transfer_lines": column_tuple(
        "transfer_id item_id quantity received_quantity damaged_quantity lost_quantity "
        "returned_quantity "
    ),
    "repair_orders": column_tuple(
        "id code plant_id status opened_on completed_at labour_rate_cents_per_hour "
        "notes created_at "
    ),
    "repair_lines": column_tuple(
        "order_id item_id quantity inspected_quantity repairable_quantity "
        "repaired_quantity condemned_quantity returned_quantity labour_minutes "
        "parts_cents "
    ),
    "invoice_runs": column_tuple(
        "id code period_start period_end tax_rate_bps status created_by approved_by "
        "created_at approved_at "
    ),
    "customer_payments": column_tuple(
        "id code customer_id amount_cents method reference paid_on created_at"
    ),
    "invoices": column_tuple(
        "id code customer_id period_start period_end status subtotal_cents tax_cents "
        "total_cents issued_on due_on created_at run_id "
    ),
    "invoice_lines": column_tuple(
        "id invoice_id item_id description quantity unit_cents amount_cents"
    ),
    "charges": column_tuple(
        "id code customer_id delivery_id item_id kind quantity unit_cents amount_cents "
        "status reason incurred_on invoice_id created_at "
    ),
    "payments": column_tuple(
        "id invoice_id amount_cents method reference paid_on created_at customer_payment_id "
    ),
    "credit_notes": column_tuple(
        "id code invoice_id amount_cents reason status created_by created_at"
    ),
    "dunning_events": column_tuple(
        "id invoice_id level as_of days_overdue balance_cents next_action_on actor created_at "
    ),
    "payment_allocations": column_tuple("customer_payment_id invoice_id amount_cents"),
    "error_events": column_tuple(
        "id fingerprint command actor error_type message status occurrences "
        "first_seen_at last_seen_at resolved_by resolved_at "
    ),
    "machine_shifts": column_tuple("machine_id weekday start_time end_time"),
    "machine_blackouts": column_tuple("id machine_id starts_at ends_at reason created_at"),
    "wash_schedules": column_tuple(
        "id code plant_id horizon_start horizon_end status unscheduled created_at"
    ),
    "wash_schedule_assignments": column_tuple(
        "schedule_id batch_id machine_id starts_at ends_at changeover_minutes due_at"
    ),
    "forecast_runs": column_tuple(
        "id code contract_id item_id horizon_days level trend_per_day residual_stddev "
        "observations created_at "
    ),
    "forecast_lines": column_tuple("run_id day expected low high"),
}
