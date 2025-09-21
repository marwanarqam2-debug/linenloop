"""Electric-fleet tables. Composed into the snapshot spec (export v56).

Parents before children so import satisfies foreign keys: EVs and
chargers, tariffs, then sessions, charge plans, battery checks,
route plans and assignments. Every column travels -- meter
readings, costs and carbon are the record, and there are no
credentials in this round to exclude.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "efleet_evs": column_tuple(
        "id code vehicle_code name connector battery_wh usable_wh "
        "rated_range_m consumption_wh_per_km max_charge_w current_soc_bps "
        "in_service_on status created_by created_at"
    ),
    "efleet_chargers": column_tuple(
        "id code plant_code name connector max_power_w bays peak_cap_w status created_by created_at"
    ),
    "efleet_tariffs": column_tuple(
        "id code name window_start window_end cents_per_kwh "
        "carbon_g_per_kwh effective_from effective_to status "
        "created_by created_at"
    ),
    "efleet_sessions": column_tuple(
        "id code ev_id charger_id tariff_id started_at ended_at "
        "meter_start_wh meter_end_wh energy_wh cost_cents carbon_g "
        "start_soc_bps end_soc_bps status created_by created_at"
    ),
    "efleet_charge_plans": column_tuple(
        "id code ev_id charger_id route_code planned_start departure_at "
        "current_soc_bps target_soc_bps needed_wh allocated_power_w "
        "peak_cap_w minutes_needed minutes_available latest_start "
        "feasible status created_by created_at"
    ),
    "efleet_battery_checks": column_tuple(
        "id code ev_id checked_on odometer_m capacity_wh soh_bps cycles "
        "note status created_by created_at"
    ),
    "efleet_route_plans": column_tuple(
        "id code plan_group route_code ev_id tariff_id distance_m stops "
        "payload_grams energy_wh carbon_g cost_cents soc_used_bps "
        "within_range is_baseline status created_by created_at"
    ),
    "efleet_assignments": column_tuple(
        "id code driver_code route_code ev_code shift_start shift_end "
        "shift_minutes break_minutes driving_minutes night_minutes "
        "violations compliant status created_by created_at"
    ),
}
