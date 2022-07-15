"""Schema migration v17: tax, escalation, deposits, statements, claims, credit."""

from __future__ import annotations

COMMERCIAL_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        17,
        """
        CREATE TABLE tax_jurisdictions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            country TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE tax_rates (
            id INTEGER PRIMARY KEY,
            jurisdiction_id INTEGER NOT NULL REFERENCES tax_jurisdictions(id),
            rate_bps INTEGER NOT NULL,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            created_at TEXT NOT NULL,
            UNIQUE (jurisdiction_id, effective_from)
        );
        CREATE TABLE site_tax_assignments (
            id INTEGER PRIMARY KEY,
            site_id INTEGER NOT NULL REFERENCES customer_sites(id),
            jurisdiction_id INTEGER NOT NULL REFERENCES tax_jurisdictions(id),
            effective_from TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (site_id, effective_from)
        );
        CREATE TABLE price_indices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            publisher TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE index_values (
            index_id INTEGER NOT NULL REFERENCES price_indices(id),
            period TEXT NOT NULL,
            value_milli INTEGER NOT NULL,
            PRIMARY KEY (index_id, period)
        );
        CREATE TABLE contract_escalations (
            contract_id INTEGER PRIMARY KEY REFERENCES contracts(id),
            index_id INTEGER NOT NULL REFERENCES price_indices(id),
            base_period TEXT NOT NULL,
            cap_bps INTEGER NOT NULL DEFAULT 0,
            floor_bps INTEGER NOT NULL DEFAULT 0,
            last_applied_period TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE escalation_events (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            period TEXT NOT NULL,
            index_change_bps INTEGER NOT NULL,
            applied_bps INTEGER NOT NULL,
            lines_changed INTEGER NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (contract_id, period)
        );
        CREATE TABLE contract_renewals (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            new_contract_id INTEGER REFERENCES contracts(id),
            proposed_starts_on TEXT NOT NULL,
            proposed_ends_on TEXT,
            price_change_bps INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'proposed',
            decided_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE TABLE deposits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            amount_cents INTEGER NOT NULL,
            method TEXT NOT NULL DEFAULT 'bank',
            received_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'held',
            created_at TEXT NOT NULL
        );
        CREATE TABLE deposit_applications (
            id INTEGER PRIMARY KEY,
            deposit_id INTEGER NOT NULL REFERENCES deposits(id),
            invoice_id INTEGER REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            kind TEXT NOT NULL DEFAULT 'applied',
            applied_on TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE statement_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'generated',
            created_at TEXT NOT NULL
        );
        CREATE TABLE statements (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES statement_runs(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            opening_cents INTEGER NOT NULL,
            invoiced_cents INTEGER NOT NULL,
            paid_cents INTEGER NOT NULL,
            credited_cents INTEGER NOT NULL,
            deposits_applied_cents INTEGER NOT NULL,
            closing_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'generated',
            UNIQUE (run_id, customer_id)
        );
        CREATE TABLE claims (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            incident_id INTEGER REFERENCES incidents(id),
            delivery_id INTEGER REFERENCES deliveries(id),
            kind TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            claimed_cents INTEGER NOT NULL,
            excess_cents INTEGER NOT NULL DEFAULT 0,
            settled_cents INTEGER NOT NULL DEFAULT 0,
            insurer TEXT NOT NULL DEFAULT '',
            insurer_reference TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'opened',
            opened_on TEXT NOT NULL,
            closed_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE credit_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            assessed_on TEXT NOT NULL,
            score INTEGER NOT NULL,
            band TEXT NOT NULL,
            recommended_limit_cents INTEGER NOT NULL,
            factors TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_tax_rates_jurisdiction ON tax_rates(jurisdiction_id, effective_from);
        CREATE INDEX idx_site_tax ON site_tax_assignments(site_id, effective_from);
        CREATE INDEX idx_deposits_customer ON deposits(customer_id, status);
        CREATE INDEX idx_claims_customer ON claims(customer_id, status);
        CREATE INDEX idx_credit_customer ON credit_assessments(customer_id, assessed_on);
        """,
    ),
)
