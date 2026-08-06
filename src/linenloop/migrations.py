"""Schema migrations: append-only, contiguity-checked, applied atomically.

Each migration is ``(version, sql)`` with versions contiguous from 1.
Never edit a shipped migration: databases in the field have already run
it, so corrections arrive as the next version. ``db.Database.migrate``
applies each pending migration in its own transaction, splitting the
script with ``sqlite3.complete_statement`` so semicolons inside comments
or strings cannot truncate a statement.
"""

from __future__ import annotations

from linenloop.migrations_access import ACCESS_MIGRATIONS
from linenloop.migrations_agri import AGRI_MIGRATIONS
from linenloop.migrations_analytics import ANALYTICS_MIGRATIONS
from linenloop.migrations_biddesk import BIDDESK_MIGRATIONS
from linenloop.migrations_capital import CAPITAL_MIGRATIONS
from linenloop.migrations_careedu import CAREEDU_MIGRATIONS
from linenloop.migrations_civic import CIVIC_MIGRATIONS
from linenloop.migrations_clinic import CLINIC_MIGRATIONS
from linenloop.migrations_commercial import COMMERCIAL_MIGRATIONS
from linenloop.migrations_construction import CONSTRUCTION_MIGRATIONS
from linenloop.migrations_customer import CUSTOMER_MIGRATIONS
from linenloop.migrations_dataplat import DATAPLAT_MIGRATIONS
from linenloop.migrations_defence import DEFENCE_MIGRATIONS
from linenloop.migrations_depot import DEPOT_MIGRATIONS
from linenloop.migrations_efleet import EFLEET_MIGRATIONS
from linenloop.migrations_energy import ENERGY_MIGRATIONS
from linenloop.migrations_esg import ESG_MIGRATIONS
from linenloop.migrations_events import EVENTS_MIGRATIONS
from linenloop.migrations_factory import FACTORY_MIGRATIONS
from linenloop.migrations_finance import FINANCE_MIGRATIONS
from linenloop.migrations_finance2 import FINANCE2_MIGRATIONS
from linenloop.migrations_flow import FLOW_MIGRATIONS
from linenloop.migrations_foodbev import FOODBEV_MIGRATIONS
from linenloop.migrations_franchise import FRANCHISE_MIGRATIONS
from linenloop.migrations_healthcare import HEALTHCARE_MIGRATIONS
from linenloop.migrations_hospitality import HOSPITALITY_MIGRATIONS
from linenloop.migrations_intl import INTL_MIGRATIONS
from linenloop.migrations_late import LATER_MIGRATIONS
from linenloop.migrations_leisure import LEISURE_MIGRATIONS
from linenloop.migrations_logistics import LOGISTICS_MIGRATIONS
from linenloop.migrations_maritime import MARITIME_MIGRATIONS
from linenloop.migrations_market import MARKET_MIGRATIONS
from linenloop.migrations_people import PEOPLE_MIGRATIONS
from linenloop.migrations_people2 import PEOPLE2_MIGRATIONS
from linenloop.migrations_perf import PERF_MIGRATIONS
from linenloop.migrations_pharma import PHARMA_MIGRATIONS
from linenloop.migrations_pieces import PIECE_MIGRATIONS
from linenloop.migrations_platform import PLATFORM_MIGRATIONS
from linenloop.migrations_portal import PORTAL_MIGRATIONS
from linenloop.migrations_production import PRODUCTION_MIGRATIONS
from linenloop.migrations_purchasing import PURCHASING_MIGRATIONS
from linenloop.migrations_resilience import RESILIENCE_MIGRATIONS
from linenloop.migrations_retail import RETAIL_MIGRATIONS
from linenloop.migrations_risk import RISK_MIGRATIONS
from linenloop.migrations_simulation import SIMULATION_MIGRATIONS
from linenloop.migrations_smartplant import SMARTPLANT_MIGRATIONS
from linenloop.migrations_sourcing import SOURCING_MIGRATIONS
from linenloop.migrations_spc import SPC_MIGRATIONS
from linenloop.migrations_stay import STAY_MIGRATIONS
from linenloop.migrations_success import SUCCESS_MIGRATIONS
from linenloop.migrations_supply import SUPPLY_MIGRATIONS
from linenloop.migrations_sustainability import SUSTAINABILITY_MIGRATIONS
from linenloop.migrations_telemetry import TELEMETRY_MIGRATIONS
from linenloop.migrations_tenancy import TENANCY_MIGRATIONS
from linenloop.migrations_tenders import TENDERS_MIGRATIONS
from linenloop.migrations_textile import TEXTILE_MIGRATIONS
from linenloop.migrations_warehouse import WAREHOUSE_MIGRATIONS
from linenloop.migrations_workflow import WORKFLOW_MIGRATIONS
from linenloop.migrations_workforce import WORKFORCE_MIGRATIONS
from linenloop.migrations_workwear import WORKWEAR_MIGRATIONS

_EARLY: tuple[tuple[int, str], ...] = (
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
)

MIGRATIONS: tuple[tuple[int, str], ...] = (
    _EARLY
    + LATER_MIGRATIONS
    + PEOPLE_MIGRATIONS
    + PURCHASING_MIGRATIONS
    + COMMERCIAL_MIGRATIONS
    + TELEMETRY_MIGRATIONS
    + PIECE_MIGRATIONS
    + CUSTOMER_MIGRATIONS
    + FINANCE_MIGRATIONS
    + SUSTAINABILITY_MIGRATIONS
    + ACCESS_MIGRATIONS
    + WORKFLOW_MIGRATIONS
    + SIMULATION_MIGRATIONS
    + DATAPLAT_MIGRATIONS
    + LOGISTICS_MIGRATIONS
    + RESILIENCE_MIGRATIONS
    + TENANCY_MIGRATIONS
    + SOURCING_MIGRATIONS
    + PRODUCTION_MIGRATIONS
    + SUCCESS_MIGRATIONS
    + RISK_MIGRATIONS
    + ANALYTICS_MIGRATIONS
    + TEXTILE_MIGRATIONS
    + ENERGY_MIGRATIONS
    + WORKFORCE_MIGRATIONS
    + TENDERS_MIGRATIONS
    + PLATFORM_MIGRATIONS
    + HEALTHCARE_MIGRATIONS
    + HOSPITALITY_MIGRATIONS
    + WORKWEAR_MIGRATIONS
    + SUPPLY_MIGRATIONS
    + FINANCE2_MIGRATIONS
    + FOODBEV_MIGRATIONS
    + CAREEDU_MIGRATIONS
    + FRANCHISE_MIGRATIONS
    + ESG_MIGRATIONS
    + MARITIME_MIGRATIONS
    + EVENTS_MIGRATIONS
    + PERF_MIGRATIONS
    + INTL_MIGRATIONS
    + PORTAL_MIGRATIONS
    + DEFENCE_MIGRATIONS
    + RETAIL_MIGRATIONS
    + SMARTPLANT_MIGRATIONS
    + MARKET_MIGRATIONS
    + CONSTRUCTION_MIGRATIONS
    + PHARMA_MIGRATIONS
    + EFLEET_MIGRATIONS
    + CAPITAL_MIGRATIONS
    + AGRI_MIGRATIONS
    + DEPOT_MIGRATIONS
    + CIVIC_MIGRATIONS
    + SPC_MIGRATIONS
    + LEISURE_MIGRATIONS
    + FACTORY_MIGRATIONS
    + PEOPLE2_MIGRATIONS
    + WAREHOUSE_MIGRATIONS
    + STAY_MIGRATIONS
    + CLINIC_MIGRATIONS
    + FLOW_MIGRATIONS
    + BIDDESK_MIGRATIONS
)
