"""Schema migration v18: plant telemetry, load plans, KPI snapshots."""

from __future__ import annotations

TELEMETRY_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        18,
        """
        CREATE TABLE meters (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            machine_id INTEGER REFERENCES machines(id),
            kind TEXT NOT NULL,
            unit TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE meter_readings (
            id INTEGER PRIMARY KEY,
            meter_id INTEGER NOT NULL REFERENCES meters(id),
            read_at TEXT NOT NULL,
            cumulative_milli INTEGER NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (meter_id, read_at)
        );
        CREATE TABLE utility_rates (
            id INTEGER PRIMARY KEY,
            kind TEXT NOT NULL,
            plant_id INTEGER REFERENCES plants(id),
            millicents_per_unit INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (kind, plant_id, effective_from)
        );
        CREATE TABLE batch_metering (
            id INTEGER PRIMARY KEY,
            batch_id INTEGER NOT NULL REFERENCES wash_batches(id),
            meter_id INTEGER REFERENCES meters(id),
            kind TEXT NOT NULL,
            quantity_milli INTEGER NOT NULL,
            cost_cents INTEGER NOT NULL,
            source TEXT NOT NULL DEFAULT 'measured',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (batch_id, kind, source)
        );
        CREATE TABLE load_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            planned_for TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed',
            created_at TEXT NOT NULL
        );
        CREATE TABLE load_plan_loads (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES load_plans(id),
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            sequence INTEGER NOT NULL,
            program TEXT NOT NULL,
            weight_grams INTEGER NOT NULL,
            utilisation_percent REAL NOT NULL,
            UNIQUE (plan_id, machine_id, sequence)
        );
        CREATE TABLE load_plan_jobs (
            load_id INTEGER NOT NULL REFERENCES load_plan_loads(id),
            job_code TEXT NOT NULL,
            weight_grams INTEGER NOT NULL,
            PRIMARY KEY (load_id, job_code)
        );
        CREATE TABLE kpi_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            metrics TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_readings_meter ON meter_readings(meter_id, read_at);
        CREATE INDEX idx_batch_metering ON batch_metering(batch_id, kind);
        CREATE INDEX idx_load_plans_plant ON load_plans(plant_id, planned_for);
        """,
    ),
)
