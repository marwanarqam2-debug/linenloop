"""Maritime & transport tables. Composed into the snapshot spec.

Parents before children so import satisfies foreign keys: ports
first, then vessels and routes that reference them, route legs,
voyages and port calls, ship programmes and their lines,
turnarounds and their lines, airline stations, blanket programmes
and flight services, rail depots, sleeper services, carriages and
depot cycles, and finally billing runs and their split lines. A
turnaround exports its feasibility snapshot (required, capacity,
shortfall) with it, so a restored database still shows why a plan
was judged infeasible rather than recomputing it against capacity
that may since have changed.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "maritime_ports": column_tuple(
        "id code name country berths laundry_capacity_pieces_per_day "
        "turnaround_crews status created_by created_at"
    ),
    "maritime_vessels": column_tuple(
        "id code name vessel_class operator home_port_id berths crew "
        "gross_tonnage status created_by created_at"
    ),
    "maritime_routes": column_tuple(
        "id code name origin_port_id destination_port_id distance_nm "
        "typical_minutes status created_by created_at"
    ),
    "maritime_route_legs": column_tuple("id route_id sequence port_id dwell_minutes"),
    "maritime_voyages": column_tuple(
        "id code vessel_id route_id starts_on ends_on status created_by created_at"
    ),
    "maritime_port_calls": column_tuple(
        "id code voyage_id vessel_id route_id port_id purpose arrives_at departs_at "
        "passengers_disembark passengers_embark status created_by created_at"
    ),
    "maritime_ship_programmes": column_tuple(
        "id code name vessel_class pieces_per_berth crew_pieces_per_crew par_sets "
        "change_interval_days unit_price_cents replacement_cents status "
        "created_by created_at"
    ),
    "maritime_ship_programme_lines": column_tuple(
        "id programme_id item_kind pieces_per_set weight_grams"
    ),
    "maritime_turnarounds": column_tuple(
        "id code port_call_id programme_id window_start window_end disembark_sets "
        "embark_sets crew_sets required_pieces capacity_pieces shortfall_pieces "
        "feasible delivered_pieces collected_pieces unit_price_cents charge_cents "
        "completion_note status created_by created_at completed_by completed_on"
    ),
    "maritime_turnaround_lines": column_tuple("id turnaround_id item_kind required_pieces"),
    "maritime_airline_stations": column_tuple(
        "id code name airport_code country daily_capacity_pieces status created_by created_at"
    ),
    "maritime_blanket_programmes": column_tuple(
        "id code airline station_id blanket_kind par_count uplift_per_flight "
        "unit_price_cents loss_charge_cents status created_by created_at"
    ),
    "maritime_flight_services": column_tuple(
        "id code programme_id flight_number service_date departs_at uplift_count "
        "return_count loss_count surplus_count charge_cents status created_by "
        "created_at closed_by closed_on"
    ),
    "maritime_rail_depots": column_tuple(
        "id code name city capacity_sets_per_day status created_by created_at"
    ),
    "maritime_sleeper_services": column_tuple(
        "id code operator depot_id route_name sets_per_berth cycle_days "
        "unit_price_cents replacement_cents status created_by created_at"
    ),
    "maritime_carriages": column_tuple(
        "id code service_id carriage_number berths status created_by created_at"
    ),
    "maritime_depot_cycles": column_tuple(
        "id code service_id depot_id cycle_date sets_required sets_delivered "
        "sets_collected shortfall_sets lost_sets charge_cents status created_by "
        "created_at closed_by closed_on"
    ),
    "maritime_billing_runs": column_tuple(
        "id code period_start period_end total_cents allocated_cents services_count "
        "payers status created_by created_at finalised_by finalised_on"
    ),
    "maritime_billing_lines": column_tuple(
        "id code run_id service_kind service_code payer weight share_bps amount_cents"
    ),
}
