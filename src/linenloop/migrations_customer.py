"""Schema migration v20: customer-facing notifications, documents, service.

Notifications are an outbox, not a sender: rules decide who should be
told what, templates render the words, and the outbox records every
message with its delivery outcome for whatever transport the operator
plugs in. Generated documents are stored with a content hash so the
exact invoice a customer received can be reproduced. Service levels
and complaint cases carry the timers that make promises measurable.
"""

from __future__ import annotations

CUSTOMER_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        20,
        """
        CREATE TABLE notification_templates (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            event_kind TEXT NOT NULL,
            channel TEXT NOT NULL DEFAULT 'email',
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE notification_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            event_kind TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            contact_role TEXT NOT NULL DEFAULT 'operations',
            channel TEXT NOT NULL DEFAULT 'email',
            template_id INTEGER NOT NULL REFERENCES notification_templates(id),
            lead_days INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE notification_outbox (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            rule_id INTEGER REFERENCES notification_rules(id),
            event_kind TEXT NOT NULL,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            contact_id INTEGER REFERENCES contacts(id),
            recipient TEXT NOT NULL,
            channel TEXT NOT NULL,
            subject TEXT NOT NULL,
            body TEXT NOT NULL,
            entity TEXT NOT NULL DEFAULT '',
            entity_code TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            attempts INTEGER NOT NULL DEFAULT 0,
            queued_at TEXT NOT NULL,
            sent_at TEXT,
            failure_reason TEXT NOT NULL DEFAULT '',
            dedupe_key TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        );
        CREATE TABLE generated_documents (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            entity_code TEXT NOT NULL,
            format TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE service_levels (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER REFERENCES customers(id),
            contract_id INTEGER REFERENCES contracts(id),
            otif_target_bps INTEGER NOT NULL DEFAULT 9500,
            credit_bps_per_point INTEGER NOT NULL DEFAULT 100,
            credit_cap_bps INTEGER NOT NULL DEFAULT 1000,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE service_credits (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            service_level_id INTEGER NOT NULL REFERENCES service_levels(id),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            otif_bps INTEGER NOT NULL,
            target_bps INTEGER NOT NULL,
            base_cents INTEGER NOT NULL,
            credit_cents INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'proposed',
            credit_note_code TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE (service_level_id, period_start, period_end)
        );
        CREATE TABLE cases (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES customer_sites(id),
            kind TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'minor',
            subject TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            assignee TEXT NOT NULL DEFAULT '',
            opened_at TEXT NOT NULL,
            first_response_due TEXT NOT NULL,
            resolution_due TEXT NOT NULL,
            first_responded_at TEXT,
            resolved_at TEXT,
            closed_at TEXT,
            resolution TEXT NOT NULL DEFAULT '',
            root_cause TEXT NOT NULL DEFAULT '',
            delivery_id INTEGER REFERENCES deliveries(id),
            invoice_id INTEGER REFERENCES invoices(id),
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE case_events (
            id INTEGER PRIMARY KEY,
            case_id INTEGER NOT NULL REFERENCES cases(id),
            event_kind TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_outbox_status ON notification_outbox(status, queued_at);
        CREATE INDEX idx_outbox_customer ON notification_outbox(customer_id, event_kind);
        CREATE INDEX idx_documents_customer ON generated_documents(customer_id, kind);
        CREATE INDEX idx_cases_customer ON cases(customer_id, status);
        CREATE INDEX idx_cases_due ON cases(status, resolution_due);
        CREATE INDEX idx_case_events_case ON case_events(case_id, created_at);
        """,
    ),
)
