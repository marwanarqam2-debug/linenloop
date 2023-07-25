"""Schema migration v32: customer success bookkeeping.

Onboarding, health, churn, QBR packs and reference visits are the
records a customer-success team argues from, so they are stored with
the same discipline as invoices: caller-supplied codes, explicit
statuses, and the facts behind every score kept as JSON next to the
score itself. A health snapshot that cannot show its components, or a
churn assessment that cannot list its reasons, would be an opinion
wearing a number's clothes.

Whitespace analysis deliberately has no table: it is a live comparison
against peer customers, and freezing it would let a stale gap be sold
after the customer already bought the service. QBR packs, by
contrast, are frozen on purpose -- the pack a customer saw in the
room must be reproducible byte for byte, hash included.
"""

from __future__ import annotations

SUCCESS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        32,
        """
        CREATE TABLE onboarding_templates (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            customer_kind TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE onboarding_template_tasks (
            id INTEGER PRIMARY KEY,
            template_id INTEGER NOT NULL REFERENCES onboarding_templates(id),
            seq INTEGER NOT NULL,
            title TEXT NOT NULL,
            owner_role TEXT NOT NULL DEFAULT 'success',
            due_offset_days INTEGER NOT NULL DEFAULT 0,
            required INTEGER NOT NULL DEFAULT 1,
            gate INTEGER NOT NULL DEFAULT 0,
            UNIQUE (template_id, seq)
        );
        CREATE TABLE onboarding_plans (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            template_id INTEGER NOT NULL REFERENCES onboarding_templates(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            starts_on TEXT NOT NULL,
            target_go_live_on TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            completed_on TEXT
        );
        CREATE INDEX idx_onboarding_plans_customer
            ON onboarding_plans(customer_id, status);
        CREATE TABLE onboarding_tasks (
            id INTEGER PRIMARY KEY,
            plan_id INTEGER NOT NULL REFERENCES onboarding_plans(id),
            seq INTEGER NOT NULL,
            title TEXT NOT NULL,
            owner_role TEXT NOT NULL DEFAULT 'success',
            owner TEXT NOT NULL DEFAULT '',
            due_on TEXT NOT NULL,
            required INTEGER NOT NULL DEFAULT 1,
            gate INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pending',
            completed_on TEXT,
            completed_by TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            UNIQUE (plan_id, seq)
        );
        CREATE INDEX idx_onboarding_tasks_due ON onboarding_tasks(status, due_on);
        CREATE TABLE health_score_configs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            otif_weight_bps INTEGER NOT NULL,
            complaints_weight_bps INTEGER NOT NULL,
            payment_weight_bps INTEGER NOT NULL,
            usage_weight_bps INTEGER NOT NULL,
            engagement_weight_bps INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE health_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            config_code TEXT NOT NULL DEFAULT '',
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            score INTEGER NOT NULL,
            band TEXT NOT NULL,
            components TEXT NOT NULL DEFAULT '{}',
            facts TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_health_snapshots_customer
            ON health_snapshots(customer_id, period_end);
        CREATE TABLE churn_assessments (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            assessed_on TEXT NOT NULL,
            points INTEGER NOT NULL,
            band TEXT NOT NULL,
            factors TEXT NOT NULL DEFAULT '[]',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_churn_customer ON churn_assessments(customer_id, assessed_on);
        CREATE TABLE qbr_packs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            quarter TEXT NOT NULL,
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            format TEXT NOT NULL DEFAULT 'text',
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            summary TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (customer_id, quarter, format)
        );
        CREATE INDEX idx_qbr_customer ON qbr_packs(customer_id, quarter);
        CREATE TABLE reference_customers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL UNIQUE REFERENCES customers(id),
            consent_status TEXT NOT NULL DEFAULT 'pending',
            consent_on TEXT,
            consent_expires_on TEXT,
            max_visits_per_quarter INTEGER NOT NULL DEFAULT 2,
            cooldown_days INTEGER NOT NULL DEFAULT 30,
            contact_name TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE reference_visits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            reference_id INTEGER NOT NULL REFERENCES reference_customers(id),
            prospect_customer_id INTEGER REFERENCES customers(id),
            prospect_name TEXT NOT NULL DEFAULT '',
            requested_on TEXT NOT NULL,
            scheduled_on TEXT,
            status TEXT NOT NULL DEFAULT 'requested',
            visitors INTEGER NOT NULL DEFAULT 1,
            feedback_score INTEGER,
            feedback TEXT NOT NULL DEFAULT '',
            outcome TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            completed_on TEXT
        );
        CREATE INDEX idx_reference_visits_ref
            ON reference_visits(reference_id, status, scheduled_on);
        """,
    ),
)
