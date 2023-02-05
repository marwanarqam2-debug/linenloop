"""Schema migration v27: logistics depth.

Territories and distance zones organise where work goes; vehicle
service schedules, maintenance events and fuel purchases track what
the fleet costs to keep moving; driver shifts record who drove and
for how long; proof-of-delivery records evidence each drop; route
exceptions log what went wrong mid-route; carriers price and settle
subcontracted overflow. Money is integer cents, distances integer
milli-kilometres, fuel integer milli-litres, and every coded entity
carries a unique code like the rest of the schema.
"""

from __future__ import annotations

LOGISTICS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        27,
        """
        CREATE TABLE territories (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE territory_sites (
            id INTEGER PRIMARY KEY,
            territory_id INTEGER NOT NULL REFERENCES territories(id),
            site_id INTEGER NOT NULL UNIQUE REFERENCES customer_sites(id),
            assigned_at TEXT NOT NULL
        );
        CREATE INDEX idx_territory_sites_territory
            ON territory_sites(territory_id);
        CREATE TABLE zones (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            min_km_milli INTEGER NOT NULL,
            max_km_milli INTEGER NOT NULL,
            delivery_fee_cents INTEGER NOT NULL,
            min_order_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_zones_plant ON zones(plant_id, status, min_km_milli);
        CREATE TABLE vehicle_service_schedules (
            id INTEGER PRIMARY KEY,
            vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
            kind TEXT NOT NULL,
            interval_days INTEGER,
            interval_km INTEGER,
            last_done_on TEXT,
            last_odometer_km INTEGER,
            next_due_on TEXT,
            next_due_km INTEGER,
            created_at TEXT NOT NULL,
            UNIQUE (vehicle_id, kind)
        );
        CREATE TABLE vehicle_maintenance_events (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
            kind TEXT NOT NULL,
            performed_on TEXT NOT NULL,
            odometer_km INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            downtime_hours INTEGER NOT NULL DEFAULT 0,
            provider TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_vehicle_maintenance_vehicle
            ON vehicle_maintenance_events(vehicle_id, performed_on);
        CREATE TABLE fuel_purchases (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
            purchased_on TEXT NOT NULL,
            litres_milli INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            odometer_km INTEGER NOT NULL,
            station TEXT NOT NULL DEFAULT '',
            full_tank INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fuel_vehicle ON fuel_purchases(vehicle_id, purchased_on);
        CREATE TABLE driver_shifts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            staff_code TEXT NOT NULL DEFAULT '',
            driver TEXT NOT NULL,
            route_id INTEGER REFERENCES routes(id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 0,
            driving_minutes INTEGER NOT NULL DEFAULT 0,
            other_work_minutes INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_driver_shifts_driver ON driver_shifts(driver, starts_at);
        CREATE TABLE pod_records (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
            received_by TEXT NOT NULL DEFAULT '',
            received_at TEXT NOT NULL,
            signature_hash TEXT NOT NULL DEFAULT '',
            signature_method TEXT NOT NULL DEFAULT 'typed',
            photo_ref TEXT NOT NULL DEFAULT '',
            photo_hash TEXT NOT NULL DEFAULT '',
            photo_taken_at TEXT,
            latitude REAL,
            longitude REAL,
            condition_notes TEXT NOT NULL DEFAULT '',
            exception_kind TEXT NOT NULL DEFAULT 'none',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pod_delivery ON pod_records(delivery_id, exception_kind);
        CREATE TABLE route_exceptions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            route_id INTEGER NOT NULL REFERENCES routes(id),
            kind TEXT NOT NULL,
            reported_at TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            resolution TEXT NOT NULL DEFAULT '',
            resolved_at TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_route_exceptions_route ON route_exceptions(route_id, status);
        CREATE TABLE carriers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL
        );
        CREATE TABLE carrier_rates (
            id INTEGER PRIMARY KEY,
            carrier_id INTEGER NOT NULL REFERENCES carriers(id),
            scope_kind TEXT NOT NULL,
            scope_code TEXT NOT NULL,
            kind TEXT NOT NULL,
            rate_cents INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_carrier_rates_scope
            ON carrier_rates(carrier_id, scope_kind, scope_code, kind);
        CREATE TABLE carrier_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            carrier_id INTEGER NOT NULL REFERENCES carriers(id),
            route_id INTEGER REFERENCES routes(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            assigned_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'assigned',
            quoted_cents INTEGER NOT NULL,
            actual_cents INTEGER,
            completed_on TEXT,
            invoice_reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_carrier_assignments_carrier
            ON carrier_assignments(carrier_id, assigned_on);
        """,
    ),
)
