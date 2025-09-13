"""Schema migration v61: electric fleet and route carbon (logistics II).

The fleet round electrifies what already exists -- vehicles and
routes keep their own records, plants are the depots -- and adds
the layer none of those carry: an EV registry keyed to a vehicle
code, depot chargers, time-of-use tariffs, metered charging
sessions, charge plans checked against the next departure and a
peak-load cap, battery-health checks, route plans compared by
energy and carbon, and driver assignments scored for wellbeing.

Units are exact integers throughout: energy in watt-hours, power
in watts, distance in metres, carbon in grams, money in USD
cents, state of charge and health in basis points. A session's
energy is its meter delta and its cost one exact division of
watt-hours times cents-per-kWh, so a charge reconciles to the
cent and the gram. Vehicle, plant and route references are coded
text validated in domain code against those registries, keeping
these tables self-contained. Nothing here drives a charger or
pays a bill: sessions and plans are the record, for operations
and invoicing elsewhere.
"""

from __future__ import annotations

EFLEET_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        61,
        """
        CREATE TABLE efleet_evs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            vehicle_code TEXT NOT NULL,
            name TEXT NOT NULL,
            connector TEXT NOT NULL,
            battery_wh INTEGER NOT NULL,
            usable_wh INTEGER NOT NULL,
            rated_range_m INTEGER NOT NULL,
            consumption_wh_per_km INTEGER NOT NULL,
            max_charge_w INTEGER NOT NULL,
            current_soc_bps INTEGER NOT NULL DEFAULT 0,
            in_service_on TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_evs_vehicle
            ON efleet_evs(vehicle_code, status);
        CREATE TABLE efleet_chargers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_code TEXT NOT NULL,
            name TEXT NOT NULL,
            connector TEXT NOT NULL,
            max_power_w INTEGER NOT NULL,
            bays INTEGER NOT NULL DEFAULT 1,
            peak_cap_w INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_chargers_plant
            ON efleet_chargers(plant_code, status);
        CREATE TABLE efleet_tariffs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            cents_per_kwh INTEGER NOT NULL,
            carbon_g_per_kwh INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_tariffs_effective
            ON efleet_tariffs(status, effective_from, effective_to);
        CREATE TABLE efleet_sessions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            ev_id INTEGER NOT NULL REFERENCES efleet_evs(id),
            charger_id INTEGER NOT NULL REFERENCES efleet_chargers(id),
            tariff_id INTEGER NOT NULL REFERENCES efleet_tariffs(id),
            started_at TEXT NOT NULL,
            ended_at TEXT NOT NULL,
            meter_start_wh INTEGER NOT NULL,
            meter_end_wh INTEGER NOT NULL,
            energy_wh INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            carbon_g INTEGER NOT NULL,
            start_soc_bps INTEGER NOT NULL,
            end_soc_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'completed',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_sessions_ev
            ON efleet_sessions(ev_id, started_at, status);
        CREATE INDEX idx_efleet_sessions_charger
            ON efleet_sessions(charger_id, started_at);
        CREATE TABLE efleet_charge_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            ev_id INTEGER NOT NULL REFERENCES efleet_evs(id),
            charger_id INTEGER NOT NULL REFERENCES efleet_chargers(id),
            route_code TEXT NOT NULL DEFAULT '',
            planned_start TEXT NOT NULL,
            departure_at TEXT NOT NULL,
            current_soc_bps INTEGER NOT NULL,
            target_soc_bps INTEGER NOT NULL,
            needed_wh INTEGER NOT NULL,
            allocated_power_w INTEGER NOT NULL,
            peak_cap_w INTEGER NOT NULL DEFAULT 0,
            minutes_needed INTEGER NOT NULL,
            minutes_available INTEGER NOT NULL,
            latest_start TEXT NOT NULL,
            feasible INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_plans_charger
            ON efleet_charge_plans(charger_id, status, planned_start);
        CREATE INDEX idx_efleet_plans_departure
            ON efleet_charge_plans(departure_at, status);
        CREATE TABLE efleet_battery_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            ev_id INTEGER NOT NULL REFERENCES efleet_evs(id),
            checked_on TEXT NOT NULL,
            odometer_m INTEGER NOT NULL,
            capacity_wh INTEGER NOT NULL,
            soh_bps INTEGER NOT NULL,
            cycles INTEGER NOT NULL DEFAULT 0,
            note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (ev_id, checked_on)
        );
        CREATE INDEX idx_efleet_battery_ev
            ON efleet_battery_checks(ev_id, checked_on);
        CREATE TABLE efleet_route_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plan_group TEXT NOT NULL,
            route_code TEXT NOT NULL DEFAULT '',
            ev_id INTEGER NOT NULL REFERENCES efleet_evs(id),
            tariff_id INTEGER NOT NULL REFERENCES efleet_tariffs(id),
            distance_m INTEGER NOT NULL,
            stops INTEGER NOT NULL DEFAULT 0,
            payload_grams INTEGER NOT NULL DEFAULT 0,
            energy_wh INTEGER NOT NULL,
            carbon_g INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            soc_used_bps INTEGER NOT NULL,
            within_range INTEGER NOT NULL DEFAULT 0,
            is_baseline INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_route_plans_group
            ON efleet_route_plans(plan_group, status, carbon_g);
        CREATE TABLE efleet_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            driver_code TEXT NOT NULL,
            route_code TEXT NOT NULL DEFAULT '',
            ev_code TEXT NOT NULL DEFAULT '',
            shift_start TEXT NOT NULL,
            shift_end TEXT NOT NULL,
            shift_minutes INTEGER NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 0,
            driving_minutes INTEGER NOT NULL DEFAULT 0,
            night_minutes INTEGER NOT NULL DEFAULT 0,
            violations TEXT NOT NULL DEFAULT '',
            compliant INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_efleet_assignments_driver
            ON efleet_assignments(driver_code, shift_start, status);
        """,
    ),
)
