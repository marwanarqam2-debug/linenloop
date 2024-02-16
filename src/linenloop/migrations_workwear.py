"""Schema migration v42: industrial workwear.

Four subsystems share one migration because they share the wearer:
PPE compliance (categories, requirements, assets, issues,
inspections, fit tests, escalations), garment personalisation
(specs, orders, order lines), locker/wardrobe management (banks,
lockers, assignments, collection rounds and their lines) and
laundry-at-home versus rental economics (cost models and persisted
scenarios). Wearers, fitting profiles and size exchanges already
exist (round N); nothing here duplicates them -- every table points
at the wearer, customer, site, contract, item, piece or staff record
it concerns. Money columns are integer USD cents, rates are basis
points, and washes-per-week is stored in milli-washes so no float
ever carries a quantity an operator typed.
"""

from __future__ import annotations

WORKWEAR_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        42,
        """
        CREATE TABLE ppe_categories (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            body_area TEXT NOT NULL,
            standard_ref TEXT NOT NULL DEFAULT '',
            inspection_interval_days INTEGER NOT NULL,
            max_service_days INTEGER,
            requires_fit_test INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE ppe_requirements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            contract_id INTEGER REFERENCES contracts(id),
            category_id INTEGER NOT NULL REFERENCES ppe_categories(id),
            department TEXT NOT NULL DEFAULT '',
            min_quantity INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_ppe_requirements_customer
            ON ppe_requirements(customer_id, status, effective_from);
        CREATE TABLE ppe_assets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            category_id INTEGER NOT NULL REFERENCES ppe_categories(id),
            item_id INTEGER REFERENCES items(id),
            piece_id INTEGER REFERENCES pieces(id),
            serial TEXT NOT NULL DEFAULT '',
            size_label TEXT NOT NULL DEFAULT '',
            manufactured_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            next_inspection_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'in_stock',
            condition_note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_ppe_assets_category ON ppe_assets(category_id, status);
        CREATE INDEX idx_ppe_assets_expiry ON ppe_assets(expires_on, status);
        CREATE TABLE ppe_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            asset_id INTEGER NOT NULL REFERENCES ppe_assets(id),
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            issued_on TEXT NOT NULL,
            due_back_on TEXT,
            returned_on TEXT,
            return_condition TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'issued',
            issued_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        -- One open issue per asset, enforced by the database as well as
        -- the domain: two wearers cannot hold the same respirator.
        CREATE UNIQUE INDEX idx_ppe_issues_open_asset
            ON ppe_issues(asset_id) WHERE status = 'issued';
        CREATE INDEX idx_ppe_issues_wearer ON ppe_issues(wearer_id, status);
        CREATE TABLE ppe_inspections (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            asset_id INTEGER NOT NULL REFERENCES ppe_assets(id),
            inspector_staff_id INTEGER REFERENCES staff(id),
            inspected_on TEXT NOT NULL,
            result TEXT NOT NULL,
            next_due_on TEXT,
            defect TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_ppe_inspections_asset
            ON ppe_inspections(asset_id, inspected_on);
        CREATE TABLE ppe_fit_tests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            category_id INTEGER NOT NULL REFERENCES ppe_categories(id),
            tester_staff_id INTEGER REFERENCES staff(id),
            tested_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            result TEXT NOT NULL,
            method TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_ppe_fit_tests_wearer
            ON ppe_fit_tests(wearer_id, category_id, expires_on);
        CREATE TABLE ppe_escalations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            category_id INTEGER NOT NULL REFERENCES ppe_categories(id),
            requirement_id INTEGER REFERENCES ppe_requirements(id),
            reason_kind TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            opened_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            assigned_staff_id INTEGER REFERENCES staff(id),
            acknowledged_by TEXT NOT NULL DEFAULT '',
            resolved_on TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        -- The sweep is idempotent: one open escalation per
        -- wearer/category/reason, however often it runs.
        CREATE UNIQUE INDEX idx_ppe_escalations_open
            ON ppe_escalations(wearer_id, category_id, reason_kind)
            WHERE status IN ('open', 'acknowledged');
        CREATE INDEX idx_ppe_escalations_status
            ON ppe_escalations(status, due_on);
        CREATE TABLE personalisation_specs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            name TEXT NOT NULL,
            method TEXT NOT NULL,
            placement TEXT NOT NULL,
            width_mm INTEGER NOT NULL,
            height_mm INTEGER NOT NULL,
            colours TEXT NOT NULL,
            max_chars INTEGER NOT NULL,
            setup_cents INTEGER NOT NULL,
            unit_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE personalisation_orders (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            spec_id INTEGER NOT NULL REFERENCES personalisation_specs(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            contract_id INTEGER REFERENCES contracts(id),
            logo_ref TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            total_cents INTEGER NOT NULL DEFAULT 0,
            requested_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            decision_reason TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_pers_orders_customer
            ON personalisation_orders(customer_id, status);
        CREATE TABLE personalisation_order_lines (
            id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL REFERENCES personalisation_orders(id),
            piece_id INTEGER REFERENCES pieces(id),
            wearer_id INTEGER REFERENCES wearers(id),
            text_content TEXT NOT NULL DEFAULT '',
            quantity INTEGER NOT NULL DEFAULT 1,
            UNIQUE (order_id, piece_id)
        );
        CREATE INDEX idx_pers_lines_piece ON personalisation_order_lines(piece_id);
        CREATE TABLE locker_banks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            name TEXT NOT NULL,
            location TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE lockers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            bank_id INTEGER NOT NULL REFERENCES locker_banks(id),
            label TEXT NOT NULL,
            compartment_kind TEXT NOT NULL,
            capacity_pieces INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'available',
            created_at TEXT NOT NULL,
            UNIQUE (bank_id, label)
        );
        CREATE INDEX idx_lockers_bank ON lockers(bank_id, status);
        CREATE TABLE locker_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            locker_id INTEGER NOT NULL REFERENCES lockers(id),
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            assigned_on TEXT NOT NULL,
            released_on TEXT,
            key_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            assigned_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE UNIQUE INDEX idx_locker_assignments_open
            ON locker_assignments(locker_id) WHERE status = 'active';
        CREATE INDEX idx_locker_assignments_wearer
            ON locker_assignments(wearer_id, status);
        CREATE TABLE collection_rounds (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            collector_staff_id INTEGER REFERENCES staff(id),
            scheduled_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            completed_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE collection_round_lines (
            id INTEGER PRIMARY KEY,
            round_id INTEGER NOT NULL REFERENCES collection_rounds(id),
            locker_id INTEGER NOT NULL REFERENCES lockers(id),
            kind TEXT NOT NULL,
            planned_pieces INTEGER NOT NULL,
            actual_pieces INTEGER,
            status TEXT NOT NULL DEFAULT 'pending',
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (round_id, locker_id, kind)
        );
        CREATE INDEX idx_round_lines_round ON collection_round_lines(round_id, status);
        CREATE TABLE cost_models (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            name TEXT NOT NULL,
            wearers INTEGER NOT NULL,
            sets_per_wearer INTEGER NOT NULL,
            washes_per_week_milli INTEGER NOT NULL,
            horizon_weeks INTEGER NOT NULL,
            garment_purchase_cents INTEGER NOT NULL,
            garment_life_washes INTEGER NOT NULL,
            home_water_cents INTEGER NOT NULL,
            home_energy_cents INTEGER NOT NULL,
            home_detergent_cents INTEGER NOT NULL,
            home_machine_cents INTEGER NOT NULL,
            home_labour_minutes INTEGER NOT NULL,
            home_labour_rate_cents INTEGER NOT NULL,
            home_admin_cents_per_week INTEGER NOT NULL,
            rental_cents_per_set_week INTEGER NOT NULL,
            delivery_cents_per_week INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            loss_bps_per_year INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE cost_scenarios (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            model_id INTEGER NOT NULL REFERENCES cost_models(id),
            label TEXT NOT NULL,
            overrides TEXT NOT NULL,
            home_total_cents INTEGER NOT NULL,
            rental_total_cents INTEGER NOT NULL,
            winner TEXT NOT NULL,
            saving_cents INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_cost_scenarios_model ON cost_scenarios(model_id, created_at);
        """,
    ),
)
