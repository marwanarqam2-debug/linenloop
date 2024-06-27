"""Schema migration v45: food & beverage (catering vertical).

Restaurant programmes hang off the existing customer/site/contract
records; chef assignments off existing wearers; money columns are
USD integer cents, shares and multipliers basis points, pieces
integer counts. Derived figures (par, score, split) are recomputed
by the domain from stated inputs, except where a snapshot must
freeze history: service-day expectations, loss unit costs, billing
lines. No personal data beyond the wearer link already stored.
"""

from __future__ import annotations

FOODBEV_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        45,
        """
        CREATE TABLE restaurant_groups (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            billing_customer_id INTEGER NOT NULL REFERENCES customers(id),
            fixed_fee_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE restaurant_group_sites (
            id INTEGER PRIMARY KEY,
            group_id INTEGER NOT NULL REFERENCES restaurant_groups(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            share_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            joined_on TEXT NOT NULL,
            left_on TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fb_group_sites_group
            ON restaurant_group_sites(group_id, status);
        CREATE INDEX idx_fb_group_sites_site
            ON restaurant_group_sites(site_id, status);
        CREATE TABLE fb_programmes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            contract_id INTEGER REFERENCES contracts(id),
            name TEXT NOT NULL,
            service_style TEXT NOT NULL,
            covers_per_day INTEGER NOT NULL,
            par_days INTEGER NOT NULL,
            service_weekdays TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fb_programmes_site ON fb_programmes(site_id, status);
        CREATE TABLE fb_programme_lines (
            id INTEGER PRIMARY KEY,
            programme_id INTEGER NOT NULL REFERENCES fb_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            role TEXT NOT NULL,
            pieces_per_cover_milli INTEGER NOT NULL,
            buffer_bps INTEGER NOT NULL DEFAULT 0,
            wash_program_override TEXT,
            UNIQUE (programme_id, item_id, role)
        );
        CREATE TABLE fb_service_days (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES fb_programmes(id),
            service_on TEXT NOT NULL,
            covers_expected INTEGER NOT NULL,
            covers_actual INTEGER NOT NULL,
            expected_table_pieces INTEGER NOT NULL,
            sets_issued INTEGER NOT NULL,
            returned_soiled INTEGER NOT NULL DEFAULT 0,
            returned_clean INTEGER NOT NULL DEFAULT 0,
            missing_pieces INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (programme_id, service_on)
        );
        CREATE INDEX idx_fb_service_days_programme
            ON fb_service_days(programme_id, service_on);
        CREATE TABLE chef_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            wearer_id INTEGER NOT NULL REFERENCES wearers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            programme_id INTEGER REFERENCES fb_programmes(id),
            chef_role TEXT NOT NULL,
            size_label TEXT NOT NULL,
            sets INTEGER NOT NULL,
            exchange_cycle_days INTEGER NOT NULL,
            personalisation TEXT NOT NULL DEFAULT '',
            starts_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_chef_assignments_site ON chef_assignments(site_id, status);
        CREATE TABLE chef_exchanges (
            id INTEGER PRIMARY KEY,
            assignment_id INTEGER NOT NULL REFERENCES chef_assignments(id),
            exchanged_on TEXT NOT NULL,
            sets_returned_soiled INTEGER NOT NULL,
            sets_issued_clean INTEGER NOT NULL,
            missing_sets INTEGER NOT NULL DEFAULT 0,
            missing_charge_cents INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_chef_exchanges_assignment
            ON chef_exchanges(assignment_id, exchanged_on);
        CREATE TABLE hygiene_audits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            programme_id INTEGER REFERENCES fb_programmes(id),
            parent_audit_id INTEGER REFERENCES hygiene_audits(id),
            auditor TEXT NOT NULL,
            scheduled_on TEXT NOT NULL,
            started_on TEXT,
            completed_on TEXT,
            pass_threshold_bps INTEGER NOT NULL,
            score_bps INTEGER,
            outcome TEXT,
            status TEXT NOT NULL DEFAULT 'scheduled',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_hygiene_audits_site ON hygiene_audits(site_id, status);
        CREATE TABLE hygiene_audit_items (
            id INTEGER PRIMARY KEY,
            audit_id INTEGER NOT NULL REFERENCES hygiene_audits(id),
            category TEXT NOT NULL,
            label TEXT NOT NULL,
            max_points INTEGER NOT NULL,
            critical INTEGER NOT NULL DEFAULT 0,
            score_points INTEGER,
            evidence TEXT NOT NULL DEFAULT '',
            UNIQUE (audit_id, label)
        );
        CREATE TABLE hygiene_actions (
            id INTEGER PRIMARY KEY,
            audit_id INTEGER NOT NULL REFERENCES hygiene_audits(id),
            description TEXT NOT NULL,
            owner TEXT NOT NULL,
            due_on TEXT NOT NULL,
            severity TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            closed_on TEXT,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_hygiene_actions_due ON hygiene_actions(status, due_on);
        CREATE TABLE soil_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES fb_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            assessed_on TEXT NOT NULL,
            pieces INTEGER NOT NULL,
            soil_score INTEGER NOT NULL,
            grade TEXT NOT NULL,
            wash_program TEXT NOT NULL,
            chemical_ml_per_piece INTEGER NOT NULL,
            surcharge_bps INTEGER NOT NULL,
            surcharge_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_soil_programme ON soil_assessments(programme_id, assessed_on);
        CREATE TABLE fb_loss_events (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES fb_programmes(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            occurred_on TEXT NOT NULL,
            discovered_on TEXT NOT NULL,
            unit_replacement_cents INTEGER NOT NULL,
            charge_bps INTEGER NOT NULL,
            charge_cents INTEGER NOT NULL,
            resolution_note TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'reported',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fb_loss_programme ON fb_loss_events(programme_id, occurred_on);
        CREATE TABLE fb_menu_seasons (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            programme_id INTEGER NOT NULL REFERENCES fb_programmes(id),
            name TEXT NOT NULL,
            menu_style TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            covers_multiplier_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fb_seasons_programme
            ON fb_menu_seasons(programme_id, status, starts_on);
        CREATE TABLE fb_menu_season_lines (
            id INTEGER PRIMARY KEY,
            season_id INTEGER NOT NULL REFERENCES fb_menu_seasons(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            multiplier_bps INTEGER NOT NULL,
            UNIQUE (season_id, item_id)
        );
        CREATE TABLE fb_billing_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            group_id INTEGER NOT NULL REFERENCES restaurant_groups(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            discount_bps INTEGER NOT NULL DEFAULT 0,
            usage_cents INTEGER NOT NULL,
            discount_cents INTEGER NOT NULL,
            fixed_fee_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_fb_billing_group ON fb_billing_runs(group_id, period_end);
        CREATE TABLE fb_billing_lines (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES fb_billing_runs(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            share_bps INTEGER NOT NULL,
            usage_cents INTEGER NOT NULL,
            discount_cents INTEGER NOT NULL,
            fixed_fee_cents INTEGER NOT NULL,
            total_cents INTEGER NOT NULL,
            UNIQUE (run_id, site_id)
        );
        """,
    ),
)
