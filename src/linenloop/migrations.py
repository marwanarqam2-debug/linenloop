"""Schema migrations: append-only, contiguity-checked, applied atomically.

Each migration is ``(version, sql)`` with versions contiguous from 1.
Never edit a shipped migration: databases in the field have already run
it, so corrections arrive as the next version. ``db.Database.migrate``
applies each pending migration in its own transaction, splitting the
script with ``sqlite3.complete_statement`` so semicolons inside comments
or strings cannot truncate a statement.
"""

from __future__ import annotations

MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        1,
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            credit_limit_cents INTEGER NOT NULL DEFAULT 0,
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL
        );
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            size_label TEXT NOT NULL DEFAULT '',
            fabric TEXT NOT NULL DEFAULT '',
            weight_grams INTEGER NOT NULL DEFAULT 0,
            rental_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            wash_program TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            delivery_weekdays TEXT NOT NULL DEFAULT 'mon,wed,fri',
            minimum_charge_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE contract_lines (
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            par_level INTEGER NOT NULL,
            rental_cents INTEGER,
            PRIMARY KEY (contract_id, item_id)
        );
        CREATE TABLE stock_balances (
            item_id INTEGER NOT NULL REFERENCES items(id),
            location TEXT NOT NULL,
            -- 0 means "not at a customer site"; a sentinel rather than NULL
            -- so the primary key actually deduplicates plant-side pools.
            customer_id INTEGER NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (item_id, location, customer_id)
        );
        CREATE TABLE stock_movements (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES items(id),
            from_location TEXT NOT NULL,
            to_location TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            quantity INTEGER NOT NULL,
            reason TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE deliveries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            scheduled_on TEXT NOT NULL,
            route_name TEXT NOT NULL DEFAULT '',
            driver TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL
        );
        CREATE TABLE delivery_lines (
            delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL,
            quantity_planned INTEGER NOT NULL,
            quantity_actual INTEGER,
            PRIMARY KEY (delivery_id, item_id, kind)
        );
        CREATE TABLE wash_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            program TEXT NOT NULL,
            machine TEXT NOT NULL DEFAULT '',
            capacity_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE TABLE wash_lines (
            batch_id INTEGER NOT NULL REFERENCES wash_batches(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            PRIMARY KEY (batch_id, item_id)
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            subtotal_cents INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            issued_on TEXT,
            due_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE invoice_lines (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            item_id INTEGER REFERENCES items(id),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL
        );
        CREATE TABLE payments (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            entity_id INTEGER,
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_contracts_customer ON contracts(customer_id);
        CREATE INDEX idx_deliveries_contract ON deliveries(contract_id, scheduled_on);
        CREATE INDEX idx_invoices_customer ON invoices(customer_id, status);
        CREATE INDEX idx_movements_item ON stock_movements(item_id, created_at);
        CREATE INDEX idx_audit_entity ON audit_log(entity, entity_id);
        """,
    ),
    (
        2,
        """
        CREATE TABLE customer_sites (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            address TEXT NOT NULL DEFAULT '',
            access_notes TEXT NOT NULL DEFAULT '',
            window_start TEXT NOT NULL DEFAULT '',
            window_end TEXT NOT NULL DEFAULT '',
            latitude REAL,
            longitude REAL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            UNIQUE (customer_id, code)
        );
        ALTER TABLE contracts ADD COLUMN site_id INTEGER REFERENCES customer_sites(id);
        CREATE INDEX idx_sites_customer ON customer_sites(customer_id, status);
        CREATE INDEX idx_contracts_site ON contracts(site_id);
        """,
    ),
    (
        3,
        """
        CREATE TABLE contacts (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            name TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'general',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            is_primary INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_contacts_customer ON contacts(customer_id, role, status);
        """,
    ),
    (
        4,
        """
        CREATE TABLE rate_cards (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL
        );
        CREATE TABLE rate_card_lines (
            card_id INTEGER NOT NULL REFERENCES rate_cards(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            min_quantity INTEGER NOT NULL,
            rental_cents INTEGER NOT NULL,
            PRIMARY KEY (card_id, item_id, min_quantity)
        );
        CREATE TABLE contract_rate_cards (
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            rate_card_id INTEGER NOT NULL REFERENCES rate_cards(id),
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            PRIMARY KEY (contract_id, effective_from)
        );
        CREATE INDEX idx_contract_rate_cards ON contract_rate_cards(contract_id, effective_from);
        """,
    ),
    (
        5,
        """
        CREATE TABLE charges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            reason TEXT NOT NULL DEFAULT '',
            incurred_on TEXT NOT NULL,
            invoice_id INTEGER REFERENCES invoices(id),
            created_at TEXT NOT NULL,
            UNIQUE (delivery_id, item_id, kind)
        );
        ALTER TABLE delivery_lines ADD COLUMN quantity_damaged INTEGER NOT NULL DEFAULT 0;
        CREATE INDEX idx_charges_customer ON charges(customer_id, status, incurred_on);
        """,
    ),
    (
        6,
        """
        CREATE TABLE vehicles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            registration TEXT NOT NULL DEFAULT '',
            capacity_grams INTEGER NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        """,
    ),
    (
        7,
        """
        CREATE TABLE routes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            scheduled_on TEXT NOT NULL,
            vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
            driver TEXT NOT NULL DEFAULT '',
            depot_latitude REAL,
            depot_longitude REAL,
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL
        );
        CREATE TABLE route_stops (
            id INTEGER PRIMARY KEY,
            route_id INTEGER NOT NULL REFERENCES routes(id),
            delivery_id INTEGER NOT NULL UNIQUE REFERENCES deliveries(id),
            sequence INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'pending',
            notes TEXT NOT NULL DEFAULT '',
            UNIQUE (route_id, sequence)
        );
        CREATE INDEX idx_routes_day ON routes(scheduled_on, status);
        """,
    ),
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
)
