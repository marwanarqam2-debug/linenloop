"""Logistics tables. Composed into the snapshot spec.

Order is parents before children: territories and zones reference
plants, territory sites reference both, vehicle schedules, events and
fuel reference vehicles, shifts and exceptions reference routes,
proofs reference deliveries, and carrier rates and assignments
reference carriers (assignments also routes and deliveries).
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "territories": column_tuple("id code name plant_id status created_at"),
    "territory_sites": column_tuple("id territory_id site_id assigned_at"),
    "zones": column_tuple(
        "id code name plant_id min_km_milli max_km_milli delivery_fee_cents "
        "min_order_cents status created_at "
    ),
    "vehicle_service_schedules": column_tuple(
        "id vehicle_id kind interval_days interval_km last_done_on last_odometer_km "
        "next_due_on next_due_km created_at "
    ),
    "vehicle_maintenance_events": column_tuple(
        "id code vehicle_id kind performed_on odometer_km cost_cents downtime_hours "
        "provider notes actor created_at "
    ),
    "fuel_purchases": column_tuple(
        "id code vehicle_id purchased_on litres_milli cost_cents odometer_km station "
        "full_tank actor created_at "
    ),
    "driver_shifts": column_tuple(
        "id code staff_code driver route_id starts_at ends_at break_minutes "
        "driving_minutes other_work_minutes status created_at "
    ),
    "pod_records": column_tuple(
        "id code delivery_id received_by received_at signature_hash signature_method "
        "photo_ref photo_hash photo_taken_at latitude longitude condition_notes "
        "exception_kind actor created_at "
    ),
    "route_exceptions": column_tuple(
        "id code route_id kind reported_at detail status resolution resolved_at actor created_at "
    ),
    "carriers": column_tuple(
        "id code name contact_email phone status payment_terms_days created_at"
    ),
    "carrier_rates": column_tuple(
        "id carrier_id scope_kind scope_code kind rate_cents effective_from "
        "effective_to created_at "
    ),
    "carrier_assignments": column_tuple(
        "id code carrier_id route_id delivery_id assigned_on status quoted_cents "
        "actual_cents completed_on invoice_reference paid_on created_at "
    ),
}
