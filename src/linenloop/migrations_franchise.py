"""Schema migration v47: franchise & network.

Franchisees are royalty-bearing operators, distinct from tenants
(data-isolation groupings): an agreement binds a franchisee to a term,
a royalty/marketing rate on a defined revenue base, a monthly minimum
and cure/notice terms. Territory grants reference the existing
``territories`` and plant assignments the existing ``plants`` -- this
round adds who may operate them under franchise, not new geography.
Money is USD integer cents, rates integer basis points; statement
figures are snapshots of the agreement terms they were computed from,
so a later renewal never restates an issued statement.
"""

from __future__ import annotations

FRANCHISE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        47,
        """
        CREATE TABLE franchisees (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            legal_name TEXT NOT NULL,
            entity_kind TEXT NOT NULL,
            contact_email TEXT NOT NULL DEFAULT '',
            registration_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'prospect',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchisees_status ON franchisees(status, code);
        CREATE TABLE franchise_agreements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            franchisee_id INTEGER NOT NULL REFERENCES franchisees(id),
            predecessor_id INTEGER REFERENCES franchise_agreements(id),
            status TEXT NOT NULL DEFAULT 'draft',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            signed_on TEXT,
            royalty_bps INTEGER NOT NULL,
            marketing_bps INTEGER NOT NULL,
            minimum_royalty_cents INTEGER NOT NULL,
            revenue_base TEXT NOT NULL,
            initial_fee_cents INTEGER NOT NULL,
            renewal_term_months INTEGER NOT NULL,
            notice_days INTEGER NOT NULL,
            cure_days INTEGER NOT NULL,
            transfer_fee_bps INTEGER NOT NULL,
            terminated_on TEXT,
            termination_kind TEXT NOT NULL DEFAULT '',
            termination_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_agreements_party
            ON franchise_agreements(franchisee_id, status, ends_on);
        CREATE TABLE franchise_territory_grants (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            territory_id INTEGER NOT NULL REFERENCES territories(id),
            exclusivity TEXT NOT NULL,
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            ended_on TEXT,
            end_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_grants_territory
            ON franchise_territory_grants(territory_id, starts_on, ends_on);
        CREATE TABLE franchise_plant_assignments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            plant_id INTEGER NOT NULL REFERENCES plants(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            ended_on TEXT,
            end_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_assignments_plant
            ON franchise_plant_assignments(plant_id, starts_on, ends_on);
        CREATE TABLE royalty_statements (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            gross_cents INTEGER NOT NULL,
            tax_collected_cents INTEGER NOT NULL,
            refunds_cents INTEGER NOT NULL,
            discounts_cents INTEGER NOT NULL,
            base_cents INTEGER NOT NULL,
            revenue_base TEXT NOT NULL,
            royalty_bps INTEGER NOT NULL,
            computed_royalty_cents INTEGER NOT NULL,
            minimum_cents INTEGER NOT NULL,
            minimum_prorated_cents INTEGER NOT NULL,
            covered_days INTEGER NOT NULL,
            days_in_month INTEGER NOT NULL,
            royalty_due_cents INTEGER NOT NULL,
            marketing_bps INTEGER NOT NULL,
            marketing_due_cents INTEGER NOT NULL,
            total_due_cents INTEGER NOT NULL,
            paid_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            issued_on TEXT,
            due_on TEXT,
            source_ref TEXT NOT NULL,
            void_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_royalty_statements_agreement
            ON royalty_statements(agreement_id, period_start, status);
        CREATE TABLE marketing_fund_entries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            amount_cents INTEGER NOT NULL,
            statement_id INTEGER REFERENCES royalty_statements(id),
            occurred_on TEXT NOT NULL,
            description TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (statement_id, kind)
        );
        CREATE INDEX idx_marketing_fund_date
            ON marketing_fund_entries(occurred_on, id);
        CREATE TABLE shared_service_pools (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            total_cents INTEGER NOT NULL,
            allocation_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            issued_on TEXT,
            due_on TEXT,
            void_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_shared_pools_status
            ON shared_service_pools(status, period_start);
        CREATE TABLE shared_service_allocations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            pool_id INTEGER NOT NULL REFERENCES shared_service_pools(id),
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            weight_units INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL,
            paid_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'allocated',
            UNIQUE (pool_id, agreement_id)
        );
        CREATE INDEX idx_shared_allocations_agreement
            ON shared_service_allocations(agreement_id, status);
        CREATE TABLE franchise_payments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            target_kind TEXT NOT NULL,
            statement_id INTEGER REFERENCES royalty_statements(id),
            allocation_id INTEGER REFERENCES shared_service_allocations(id),
            amount_cents INTEGER NOT NULL,
            paid_on TEXT NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_payments_target
            ON franchise_payments(target_kind, statement_id, allocation_id);
        CREATE TABLE franchise_audits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            kind TEXT NOT NULL,
            scheduled_on TEXT NOT NULL,
            auditor TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'scheduled',
            completed_on TEXT,
            score_bps INTEGER,
            outcome TEXT NOT NULL DEFAULT '',
            cancel_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_audits_agreement
            ON franchise_audits(agreement_id, scheduled_on, status);
        CREATE TABLE franchise_audit_findings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            audit_id INTEGER NOT NULL REFERENCES franchise_audits(id),
            severity TEXT NOT NULL,
            description TEXT NOT NULL,
            raised_on TEXT NOT NULL,
            cure_days INTEGER NOT NULL,
            due_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            cured_on TEXT,
            evidence_ref TEXT NOT NULL DEFAULT '',
            waive_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_findings_due
            ON franchise_audit_findings(status, due_on, severity);
        CREATE TABLE franchise_transfers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            agreement_id INTEGER NOT NULL REFERENCES franchise_agreements(id),
            from_franchisee_id INTEGER NOT NULL REFERENCES franchisees(id),
            to_franchisee_id INTEGER NOT NULL REFERENCES franchisees(id),
            proposed_on TEXT NOT NULL,
            effective_on TEXT NOT NULL,
            price_cents INTEGER NOT NULL,
            transfer_fee_bps INTEGER NOT NULL,
            fee_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT,
            decision_reason TEXT NOT NULL DEFAULT '',
            completed_on TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_transfers_agreement
            ON franchise_transfers(agreement_id, status);
        CREATE TABLE franchise_opening_projects (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            franchisee_id INTEGER NOT NULL REFERENCES franchisees(id),
            agreement_id INTEGER REFERENCES franchise_agreements(id),
            territory_id INTEGER REFERENCES territories(id),
            plant_id INTEGER REFERENCES plants(id),
            site_name TEXT NOT NULL,
            target_open_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'prospect',
            launched_on TEXT,
            abandon_reason TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_franchise_opening_status
            ON franchise_opening_projects(status, target_open_on);
        CREATE TABLE franchise_opening_items (
            id INTEGER PRIMARY KEY,
            project_id INTEGER NOT NULL REFERENCES franchise_opening_projects(id),
            item_key TEXT NOT NULL,
            label TEXT NOT NULL,
            required INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'pending',
            due_on TEXT NOT NULL,
            completed_on TEXT,
            evidence_ref TEXT NOT NULL DEFAULT '',
            waive_reason TEXT NOT NULL DEFAULT '',
            UNIQUE (project_id, item_key)
        );
        CREATE INDEX idx_franchise_opening_items_project
            ON franchise_opening_items(project_id, status);
        """,
    ),
)
