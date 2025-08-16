"""Schema migration v59: construction and trades laundry.

Site workwear is not hotel linen with dirtier sheets: garments are
issued to a worker code on a crew at a site, soil and contamination
classes price the wash, and the exchange cadence is a site promise.
Around that core sit the adjacencies a builder actually buys from
the same counter -- tool and plant hire with off-hire inspections
and damage/loss charges, subcontracted laundry batches settled
after a quality check, welfare-unit servicing, PPE-for-trades
compliance checks, and a site charge apportioned across trades.

Money is integer USD cents, ratios are basis points, quantities are
whole pieces. Rates, deposits and replacement values are snapshotted
onto the contract, issue or batch that uses them, so a later price
change never rewrites what a settlement obliges. Nothing here moves
money: settlements record what is owed, for invoicing elsewhere.
"""

from __future__ import annotations

CONSTRUCTION_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        59,
        """
        CREATE TABLE construction_sites (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            phase TEXT NOT NULL DEFAULT 'structure',
            soil_class TEXT NOT NULL DEFAULT 'standard',
            exchange_cadence_days INTEGER NOT NULL DEFAULT 7,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_sites_customer
            ON construction_sites(customer_id, status);
        CREATE TABLE construction_crews (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES construction_sites(id),
            trade TEXT NOT NULL,
            name TEXT NOT NULL,
            headcount INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_crews_site
            ON construction_crews(site_id, status);
        CREATE TABLE construction_workers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            crew_id INTEGER NOT NULL REFERENCES construction_crews(id),
            name TEXT NOT NULL,
            garment_size TEXT NOT NULL DEFAULT '',
            ppe_profile TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_workers_crew
            ON construction_workers(crew_id, status);
        CREATE TABLE construction_garment_issues (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            worker_id INTEGER NOT NULL REFERENCES construction_workers(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            soil_class TEXT NOT NULL,
            surcharge_bps INTEGER NOT NULL DEFAULT 0,
            unit_charge_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            issued_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            returned_quantity INTEGER NOT NULL DEFAULT 0,
            lost_quantity INTEGER NOT NULL DEFAULT 0,
            late_days INTEGER NOT NULL DEFAULT 0,
            base_cents INTEGER NOT NULL DEFAULT 0,
            surcharge_cents INTEGER NOT NULL DEFAULT 0,
            lost_cents INTEGER NOT NULL DEFAULT 0,
            late_cents INTEGER NOT NULL DEFAULT 0,
            charge_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'issued',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_issues_worker
            ON construction_garment_issues(worker_id, status, due_on);
        CREATE TABLE construction_ppe_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            worker_id INTEGER NOT NULL REFERENCES construction_workers(id),
            ppe_kind TEXT NOT NULL,
            checked_on TEXT NOT NULL,
            expires_on TEXT NOT NULL,
            result TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'recorded',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_ppe_worker
            ON construction_ppe_checks(worker_id, checked_on);
        CREATE TABLE construction_hire_items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            plant_id INTEGER REFERENCES plants(id),
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            daily_rate_cents INTEGER NOT NULL,
            deposit_cents INTEGER NOT NULL DEFAULT 0,
            replacement_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'available',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_hire_items_status
            ON construction_hire_items(status, category);
        CREATE TABLE construction_hire_contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES construction_sites(id),
            hire_item_id INTEGER NOT NULL
                REFERENCES construction_hire_items(id),
            starts_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            daily_rate_cents INTEGER NOT NULL,
            deposit_cents INTEGER NOT NULL DEFAULT 0,
            hire_days INTEGER NOT NULL DEFAULT 0,
            hire_cents INTEGER NOT NULL DEFAULT 0,
            damage_cents INTEGER NOT NULL DEFAULT 0,
            loss_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            deposit_applied_cents INTEGER NOT NULL DEFAULT 0,
            balance_due_cents INTEGER NOT NULL DEFAULT 0,
            deposit_refund_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'reserved',
            created_by TEXT NOT NULL,
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_hire_contracts_site
            ON construction_hire_contracts(site_id, status, due_on);
        CREATE TABLE construction_hire_inspections (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL
                REFERENCES construction_hire_contracts(id),
            kind TEXT NOT NULL,
            condition TEXT NOT NULL,
            damage_cents INTEGER NOT NULL DEFAULT 0,
            loss_cents INTEGER NOT NULL DEFAULT 0,
            inspected_on TEXT NOT NULL,
            inspector TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (contract_id, kind)
        );
        CREATE INDEX idx_construction_inspections_contract
            ON construction_hire_inspections(contract_id, kind);
        CREATE TABLE construction_subcontractors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            speciality TEXT NOT NULL DEFAULT 'general',
            capacity_pieces_per_day INTEGER NOT NULL,
            rate_cents_per_piece INTEGER NOT NULL,
            retention_bps INTEGER NOT NULL DEFAULT 0,
            quality_threshold_bps INTEGER NOT NULL DEFAULT 500,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE construction_sub_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            subcontractor_id INTEGER NOT NULL
                REFERENCES construction_subcontractors(id),
            site_id INTEGER NOT NULL REFERENCES construction_sites(id),
            pieces INTEGER NOT NULL,
            soil_class TEXT NOT NULL DEFAULT 'standard',
            rate_cents_per_piece INTEGER NOT NULL,
            sent_on TEXT NOT NULL,
            due_on TEXT NOT NULL,
            returned_on TEXT NOT NULL DEFAULT '',
            returned_pieces INTEGER NOT NULL DEFAULT 0,
            rejected_pieces INTEGER NOT NULL DEFAULT 0,
            accepted_pieces INTEGER NOT NULL DEFAULT 0,
            defect_bps INTEGER NOT NULL DEFAULT 0,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            deduction_cents INTEGER NOT NULL DEFAULT 0,
            retention_cents INTEGER NOT NULL DEFAULT 0,
            net_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'sent',
            created_by TEXT NOT NULL,
            settled_by TEXT NOT NULL DEFAULT '',
            settled_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_batches_sub
            ON construction_sub_batches(subcontractor_id, status, due_on);
        CREATE TABLE construction_sub_checks (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            batch_id INTEGER NOT NULL
                REFERENCES construction_sub_batches(id),
            sample_pieces INTEGER NOT NULL,
            defects INTEGER NOT NULL,
            defect_bps INTEGER NOT NULL,
            verdict TEXT NOT NULL,
            checked_on TEXT NOT NULL,
            checker TEXT NOT NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (batch_id)
        );
        CREATE TABLE construction_welfare_units (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES construction_sites(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            capacity INTEGER NOT NULL DEFAULT 0,
            service_cadence_days INTEGER NOT NULL DEFAULT 7,
            towel_par INTEGER NOT NULL DEFAULT 0,
            consumable_cents_per_service INTEGER NOT NULL DEFAULT 0,
            service_cents INTEGER NOT NULL DEFAULT 0,
            installed_on TEXT NOT NULL,
            last_serviced_on TEXT NOT NULL DEFAULT '',
            next_service_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_welfare_site
            ON construction_welfare_units(site_id, status, next_service_on);
        CREATE TABLE construction_welfare_services (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            unit_id INTEGER NOT NULL
                REFERENCES construction_welfare_units(id),
            serviced_on TEXT NOT NULL,
            towels_exchanged INTEGER NOT NULL DEFAULT 0,
            consumables_cents INTEGER NOT NULL DEFAULT 0,
            service_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            next_service_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'completed',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_services_unit
            ON construction_welfare_services(unit_id, serviced_on);
        CREATE TABLE construction_site_charges (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            site_id INTEGER NOT NULL REFERENCES construction_sites(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            total_cents INTEGER NOT NULL,
            allocated_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            allocated_by TEXT NOT NULL DEFAULT '',
            allocated_on TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_construction_charges_site
            ON construction_site_charges(site_id, status, period_start);
        CREATE TABLE construction_cost_allocations (
            id INTEGER PRIMARY KEY,
            charge_id INTEGER NOT NULL
                REFERENCES construction_site_charges(id),
            crew_id INTEGER NOT NULL REFERENCES construction_crews(id),
            headcount INTEGER NOT NULL,
            share_bps INTEGER NOT NULL DEFAULT 0,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            UNIQUE (charge_id, crew_id)
        );
        CREATE INDEX idx_construction_allocations_charge
            ON construction_cost_allocations(charge_id);
        """,
    ),
)
