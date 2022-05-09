"""Later schema migrations (v8 onwards): plants, planning, billing depth.

Split from :mod:`linenloop.migrations` at a version boundary so neither
file grows into a god file; the composed tuple there is the single
append-only sequence the migrator checks for contiguity.
"""

from __future__ import annotations

LATER_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        8,
        """
        CREATE TABLE plants (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            address TEXT NOT NULL DEFAULT '',
            latitude REAL,
            longitude REAL,
            daily_capacity_grams INTEGER NOT NULL DEFAULT 0,
            is_default INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        ALTER TABLE contracts ADD COLUMN plant_id INTEGER REFERENCES plants(id);
        ALTER TABLE deliveries ADD COLUMN plant_id INTEGER REFERENCES plants(id);
        ALTER TABLE wash_batches ADD COLUMN plant_id INTEGER REFERENCES plants(id);
        CREATE TABLE stock_balances_v8 (
            item_id INTEGER NOT NULL REFERENCES items(id),
            location TEXT NOT NULL,
            customer_id INTEGER NOT NULL DEFAULT 0,
            plant_id INTEGER NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (item_id, location, customer_id, plant_id)
        );
        INSERT INTO stock_balances_v8 (item_id, location, customer_id, plant_id, quantity)
            SELECT item_id, location, customer_id, 0, quantity FROM stock_balances;
        DROP TABLE stock_balances;
        ALTER TABLE stock_balances_v8 RENAME TO stock_balances;
        ALTER TABLE stock_movements ADD COLUMN from_plant_id INTEGER NOT NULL DEFAULT 0;
        ALTER TABLE stock_movements ADD COLUMN to_plant_id INTEGER NOT NULL DEFAULT 0;
        CREATE INDEX idx_balances_plant ON stock_balances(plant_id, location);
        CREATE INDEX idx_contracts_plant ON contracts(plant_id);
        CREATE INDEX idx_batches_plant ON wash_batches(plant_id, status);
        """,
    ),
    (
        9,
        """
        CREATE TABLE transfers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            from_plant_id INTEGER NOT NULL REFERENCES plants(id),
            to_plant_id INTEGER NOT NULL REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'planned',
            scheduled_on TEXT,
            driver TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            dispatched_at TEXT,
            received_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE transfer_lines (
            transfer_id INTEGER NOT NULL REFERENCES transfers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            received_quantity INTEGER NOT NULL DEFAULT 0,
            damaged_quantity INTEGER NOT NULL DEFAULT 0,
            lost_quantity INTEGER NOT NULL DEFAULT 0,
            returned_quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (transfer_id, item_id)
        );
        CREATE INDEX idx_transfers_status ON transfers(status, dispatched_at);
        CREATE INDEX idx_transfers_plants ON transfers(from_plant_id, to_plant_id);
        """,
    ),
    (
        10,
        """
        CREATE TABLE repair_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            status TEXT NOT NULL DEFAULT 'open',
            opened_on TEXT,
            completed_at TEXT,
            labour_rate_cents_per_hour INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE repair_lines (
            order_id INTEGER NOT NULL REFERENCES repair_orders(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            inspected_quantity INTEGER NOT NULL DEFAULT 0,
            repairable_quantity INTEGER NOT NULL DEFAULT 0,
            repaired_quantity INTEGER NOT NULL DEFAULT 0,
            condemned_quantity INTEGER NOT NULL DEFAULT 0,
            returned_quantity INTEGER NOT NULL DEFAULT 0,
            labour_minutes INTEGER NOT NULL DEFAULT 0,
            parts_cents INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (order_id, item_id)
        );
        CREATE INDEX idx_repair_orders_status ON repair_orders(status, plant_id);
        """,
    ),
    (
        11,
        """
        CREATE TABLE machines (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            capacity_grams INTEGER NOT NULL,
            programs TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'active',
            cycle_count INTEGER NOT NULL DEFAULT 0,
            installed_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE maintenance_schedules (
            id INTEGER PRIMARY KEY,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            name TEXT NOT NULL,
            interval_days INTEGER,
            interval_cycles INTEGER,
            last_done_on TEXT,
            last_cycle_count INTEGER,
            next_due_on TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (machine_id, name)
        );
        CREATE TABLE maintenance_events (
            id INTEGER PRIMARY KEY,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            schedule_id INTEGER REFERENCES maintenance_schedules(id),
            kind TEXT NOT NULL,
            started_at TEXT NOT NULL,
            ended_at TEXT,
            downtime_minutes INTEGER,
            cost_cents INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        ALTER TABLE wash_batches ADD COLUMN machine_id INTEGER REFERENCES machines(id);
        CREATE INDEX idx_machines_plant ON machines(plant_id, status);
        CREATE INDEX idx_maintenance_machine ON maintenance_events(machine_id, started_at);
        """,
    ),
    (
        12,
        """
        CREATE TABLE machine_shifts (
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            weekday INTEGER NOT NULL,
            start_time TEXT NOT NULL,
            end_time TEXT NOT NULL,
            PRIMARY KEY (machine_id, weekday)
        );
        CREATE TABLE machine_blackouts (
            id INTEGER PRIMARY KEY,
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE wash_schedules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            horizon_start TEXT NOT NULL,
            horizon_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            unscheduled TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL
        );
        CREATE TABLE wash_schedule_assignments (
            schedule_id INTEGER NOT NULL REFERENCES wash_schedules(id),
            batch_id INTEGER NOT NULL REFERENCES wash_batches(id),
            machine_id INTEGER NOT NULL REFERENCES machines(id),
            starts_at TEXT NOT NULL,
            ends_at TEXT NOT NULL,
            changeover_minutes INTEGER NOT NULL DEFAULT 0,
            due_at TEXT NOT NULL,
            PRIMARY KEY (schedule_id, batch_id)
        );
        CREATE TABLE forecast_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            horizon_days INTEGER NOT NULL,
            level REAL NOT NULL,
            trend_per_day REAL NOT NULL,
            residual_stddev REAL NOT NULL,
            observations INTEGER NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE forecast_lines (
            run_id INTEGER NOT NULL REFERENCES forecast_runs(id),
            day TEXT NOT NULL,
            expected REAL NOT NULL,
            low REAL NOT NULL,
            high REAL NOT NULL,
            PRIMARY KEY (run_id, day)
        );
        CREATE INDEX idx_blackouts_machine ON machine_blackouts(machine_id, starts_at);
        CREATE INDEX idx_assignments_schedule ON wash_schedule_assignments(schedule_id, starts_at);
        """,
    ),
    (
        13,
        """
        CREATE TABLE invoice_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            tax_rate_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            approved_by TEXT,
            created_at TEXT NOT NULL,
            approved_at TEXT
        );
        ALTER TABLE invoices ADD COLUMN run_id INTEGER REFERENCES invoice_runs(id);
        CREATE TABLE credit_notes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'issued',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE dunning_events (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            level INTEGER NOT NULL,
            as_of TEXT NOT NULL,
            days_overdue INTEGER NOT NULL,
            balance_cents INTEGER NOT NULL,
            next_action_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE customer_payments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            amount_cents INTEGER NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE payment_allocations (
            customer_payment_id INTEGER NOT NULL REFERENCES customer_payments(id),
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            PRIMARY KEY (customer_payment_id, invoice_id)
        );
        ALTER TABLE payments ADD COLUMN customer_payment_id
            INTEGER REFERENCES customer_payments(id);
        CREATE INDEX idx_credit_notes_invoice ON credit_notes(invoice_id);
        CREATE INDEX idx_dunning_invoice ON dunning_events(invoice_id, level);
        CREATE INDEX idx_allocations_payment ON payment_allocations(customer_payment_id);
        """,
    ),
    (
        14,
        """
        CREATE TABLE error_events (
            id INTEGER PRIMARY KEY,
            fingerprint TEXT NOT NULL,
            command TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL DEFAULT '',
            error_type TEXT NOT NULL,
            message TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            occurrences INTEGER NOT NULL DEFAULT 1,
            first_seen_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            resolved_by TEXT,
            resolved_at TEXT
        );
        CREATE INDEX idx_error_events_fingerprint ON error_events(fingerprint);
        """,
    ),
)
