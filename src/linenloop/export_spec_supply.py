"""Supply-chain tables. Composed into the snapshot spec.

Doors, windows, appointments, lanes, shipments, returns and the
trolley fleet travel with an export: restoring into a fresh
database should not lose tomorrow's dock bookings or forget
which cages are at which customer. Parents are declared before
children so import satisfies the foreign keys.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "dock_doors": column_tuple(
        "id code plant_id name kind open_time close_time max_pallets max_weight_grams "
        "detention_cents_per_quarter status created_at "
    ),
    "supplier_delivery_windows": column_tuple(
        "id code supplier_id plant_id weekdays starts_on ends_on window_start "
        "window_end slot_minutes max_pallets status created_at "
    ),
    "dock_appointments": column_tuple(
        "id code door_id direction source_kind supplier_id customer_id carrier_id "
        "vehicle_id purchase_order_id transfer_id route_id vehicle_registration "
        "scheduled_start scheduled_end pallets pieces weight_grams status arrived_at "
        "unloading_started_at completed_at late_minutes detention_minutes "
        "detention_cents reason created_by created_at "
    ),
    "crossdock_lanes": column_tuple(
        "id code plant_id name inbound_door_id outbound_door_id max_pallets "
        "target_dwell_minutes status created_at "
    ),
    "crossdock_shipments": column_tuple(
        "id code lane_id source_kind supplier_id customer_id transfer_id appointment_id "
        "destination_kind destination_customer_id destination_plant_id route_id "
        "expected_at received_at sorting_started_at staged_at loaded_at departed_at "
        "pallets weight_grams status held_from hold_reason dwell_minutes dwell_breach "
        "created_by created_at "
    ),
    "crossdock_lines": column_tuple(
        "id shipment_id item_id quantity_expected quantity_damaged quantity_sorted quantity_loaded "
    ),
    "crossdock_sorts": column_tuple("id line_id bin_code quantity sorted_at actor"),
    "returns_centres": column_tuple(
        "id code plant_id name daily_capacity_pieces wash_cents_per_piece "
        "repair_cents_per_piece downgrade_cents_per_piece disposal_cents_per_piece "
        "status created_at "
    ),
    "returns_intakes": column_tuple(
        "id code centre_id source_kind customer_id supplier_id delivery_id "
        "crossdock_shipment_id received_at declared_pieces counted_pieces counted_at "
        "contaminated_pieces status reason closed_at created_by created_at "
    ),
    "returns_lines": column_tuple("id intake_id item_id quantity_received graded"),
    "returns_grade_counts": column_tuple(
        "id line_id grade disposition quantity reason graded_at actor"
    ),
    "returns_dispositions": column_tuple(
        "id code intake_id line_id item_id grade disposition quantity stock_from "
        "handling_cents contaminated status destination_ref routed_at completed_at "
    ),
    "trolleys": column_tuple(
        "id code kind home_plant_id name capacity_pieces capacity_grams "
        "purchase_cost_cents acquired_on useful_life_months service_interval_days "
        "last_service_on last_inspection_on status condition location_kind "
        "location_plant_id location_customer_id location_vehicle_id "
        "location_supplier_id last_seen_at lost_at loss_reason writeoff_cents "
        "created_at "
    ),
    "trolley_movements": column_tuple(
        "id trolley_id from_kind from_ref to_kind to_ref load_pieces load_grams "
        "moved_at actor note "
    ),
    "trolley_maintenance": column_tuple(
        "id code trolley_id kind scheduled_on status cost_cents completed_on "
        "condition_after notes created_at "
    ),
}
