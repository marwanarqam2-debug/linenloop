"""Schema migration v49: maritime & transport linen vertical.

Ships, aircraft and sleeper trains all turn linen around against a
deadline the laundry does not control: a cruise ship swaps every
cabin set between disembarkation and embarkation, an airline uplifts
blankets at a station and counts what comes back, a sleeper service
exchanges berth sets at a depot on a fixed cycle. This round models
that work directly -- ports, vessels, routes, voyages, port calls,
ship programmes per vessel class, turnaround feasibility against
port capacity, airline blanket uplift/return/loss, sleeper depot
cycles, and billing splits per voyage, flight and train service.

Counts are exact integers and money is exact integer USD cents. A
turnaround that cannot be laundered inside its window is stored as
infeasible with its shortfall named, never quietly trimmed to fit.
"""

from __future__ import annotations

MARITIME_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        49,
        """
        CREATE TABLE maritime_ports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            country TEXT NOT NULL,
            berths INTEGER NOT NULL,
            laundry_capacity_pieces_per_day INTEGER NOT NULL,
            turnaround_crews INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maritime_vessels (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            vessel_class TEXT NOT NULL,
            operator TEXT NOT NULL,
            home_port_id INTEGER NOT NULL REFERENCES maritime_ports(id),
            berths INTEGER NOT NULL,
            crew INTEGER NOT NULL,
            gross_tonnage INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_maritime_vessels_class
            ON maritime_vessels(vessel_class, status);
        CREATE TABLE maritime_routes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            origin_port_id INTEGER NOT NULL REFERENCES maritime_ports(id),
            destination_port_id INTEGER NOT NULL REFERENCES maritime_ports(id),
            distance_nm INTEGER NOT NULL,
            typical_minutes INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maritime_route_legs (
            id INTEGER PRIMARY KEY,
            route_id INTEGER NOT NULL REFERENCES maritime_routes(id),
            sequence INTEGER NOT NULL,
            port_id INTEGER NOT NULL REFERENCES maritime_ports(id),
            dwell_minutes INTEGER NOT NULL,
            UNIQUE (route_id, sequence),
            UNIQUE (route_id, port_id)
        );
        CREATE INDEX idx_maritime_route_legs ON maritime_route_legs(route_id, sequence);
        CREATE TABLE maritime_voyages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            vessel_id INTEGER NOT NULL REFERENCES maritime_vessels(id),
            route_id INTEGER REFERENCES maritime_routes(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_maritime_voyages_vessel
            ON maritime_voyages(vessel_id, starts_on, status);
        CREATE TABLE maritime_port_calls (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            voyage_id INTEGER REFERENCES maritime_voyages(id),
            vessel_id INTEGER NOT NULL REFERENCES maritime_vessels(id),
            route_id INTEGER REFERENCES maritime_routes(id),
            port_id INTEGER NOT NULL REFERENCES maritime_ports(id),
            purpose TEXT NOT NULL,
            arrives_at TEXT NOT NULL,
            departs_at TEXT NOT NULL,
            passengers_disembark INTEGER NOT NULL DEFAULT 0,
            passengers_embark INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_maritime_calls_vessel
            ON maritime_port_calls(vessel_id, arrives_at, status);
        CREATE INDEX idx_maritime_calls_port
            ON maritime_port_calls(port_id, arrives_at, status);
        CREATE TABLE maritime_ship_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            vessel_class TEXT NOT NULL,
            pieces_per_berth INTEGER NOT NULL,
            crew_pieces_per_crew INTEGER NOT NULL,
            par_sets INTEGER NOT NULL,
            change_interval_days INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_maritime_ship_programmes
            ON maritime_ship_programmes(vessel_class, status);
        CREATE TABLE maritime_ship_programme_lines (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES maritime_ship_programmes(id),
            item_kind TEXT NOT NULL,
            pieces_per_set INTEGER NOT NULL,
            weight_grams INTEGER NOT NULL,
            UNIQUE (programme_id, item_kind)
        );
        CREATE TABLE maritime_turnarounds (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            port_call_id INTEGER NOT NULL UNIQUE REFERENCES maritime_port_calls(id),
            programme_id INTEGER NOT NULL REFERENCES maritime_ship_programmes(id),
            window_start TEXT NOT NULL,
            window_end TEXT NOT NULL,
            disembark_sets INTEGER NOT NULL,
            embark_sets INTEGER NOT NULL,
            crew_sets INTEGER NOT NULL,
            required_pieces INTEGER NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            shortfall_pieces INTEGER NOT NULL,
            feasible INTEGER NOT NULL,
            delivered_pieces INTEGER NOT NULL DEFAULT 0,
            collected_pieces INTEGER NOT NULL DEFAULT 0,
            unit_price_cents INTEGER NOT NULL,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            completion_note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            completed_by TEXT NOT NULL DEFAULT '',
            completed_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_maritime_turnarounds_window
            ON maritime_turnarounds(window_start, status);
        CREATE TABLE maritime_turnaround_lines (
            id INTEGER PRIMARY KEY,
            turnaround_id INTEGER NOT NULL REFERENCES maritime_turnarounds(id),
            item_kind TEXT NOT NULL,
            required_pieces INTEGER NOT NULL,
            UNIQUE (turnaround_id, item_kind)
        );
        CREATE TABLE maritime_airline_stations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            airport_code TEXT NOT NULL,
            country TEXT NOT NULL,
            daily_capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maritime_blanket_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            airline TEXT NOT NULL,
            station_id INTEGER NOT NULL REFERENCES maritime_airline_stations(id),
            blanket_kind TEXT NOT NULL,
            par_count INTEGER NOT NULL,
            uplift_per_flight INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            loss_charge_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_maritime_blanket_programmes
            ON maritime_blanket_programmes(station_id, status);
        CREATE TABLE maritime_flight_services (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES maritime_blanket_programmes(id),
            flight_number TEXT NOT NULL,
            service_date TEXT NOT NULL,
            departs_at TEXT NOT NULL,
            uplift_count INTEGER NOT NULL,
            return_count INTEGER NOT NULL DEFAULT 0,
            loss_count INTEGER NOT NULL DEFAULT 0,
            surplus_count INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_maritime_flights_date
            ON maritime_flight_services(service_date, status);
        CREATE TABLE maritime_rail_depots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            city TEXT NOT NULL,
            capacity_sets_per_day INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maritime_sleeper_services (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            operator TEXT NOT NULL,
            depot_id INTEGER NOT NULL REFERENCES maritime_rail_depots(id),
            route_name TEXT NOT NULL,
            sets_per_berth INTEGER NOT NULL,
            cycle_days INTEGER NOT NULL,
            unit_price_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maritime_carriages (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL REFERENCES maritime_sleeper_services(id),
            carriage_number TEXT NOT NULL,
            berths INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (service_id, carriage_number)
        );
        CREATE INDEX idx_maritime_carriages ON maritime_carriages(service_id, status);
        CREATE TABLE maritime_depot_cycles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            service_id INTEGER NOT NULL REFERENCES maritime_sleeper_services(id),
            depot_id INTEGER NOT NULL REFERENCES maritime_rail_depots(id),
            cycle_date TEXT NOT NULL,
            sets_required INTEGER NOT NULL,
            sets_delivered INTEGER NOT NULL DEFAULT 0,
            sets_collected INTEGER NOT NULL DEFAULT 0,
            shortfall_sets INTEGER NOT NULL DEFAULT 0,
            lost_sets INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'planned',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            closed_by TEXT NOT NULL DEFAULT '',
            closed_on TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_maritime_cycles_date
            ON maritime_depot_cycles(cycle_date, status);
        CREATE TABLE maritime_billing_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            allocated_cents INTEGER NOT NULL,
            services_count INTEGER NOT NULL,
            payers TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            finalised_by TEXT NOT NULL DEFAULT '',
            finalised_on TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE maritime_billing_lines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            run_id INTEGER NOT NULL REFERENCES maritime_billing_runs(id),
            service_kind TEXT NOT NULL,
            service_code TEXT NOT NULL,
            payer TEXT NOT NULL,
            weight INTEGER NOT NULL,
            share_bps INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            UNIQUE (run_id, service_kind, service_code, payer)
        );
        CREATE INDEX idx_maritime_billing_lines
            ON maritime_billing_lines(run_id, service_kind, service_code);
        """,
    ),
)
