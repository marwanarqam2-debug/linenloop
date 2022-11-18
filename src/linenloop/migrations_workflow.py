"""Schema migration v24: workflow definitions, approvals, delegation, SoD.

The approval layer sits alongside the existing second-person rules in
purchase orders and credit rather than replacing them: a request records
who asked, who decided, and whether quorum applied the outcome through
the existing domain function. Definitions are versioned by code, so the
pair (code, version) is unique instead of the code alone; instances pin
the definition row they started under, so activating a new version can
never rewrite a running approval. Delegations, policies and SoD rules
are plain coded entities. ``app_settings`` holds the strict-actor mode
switch; escalation events are unique per reference and ladder level so
the sweep is idempotent by construction.
"""

from __future__ import annotations

WORKFLOW_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        24,
        """
        CREATE TABLE workflow_definitions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL,
            name TEXT NOT NULL,
            entity_kind TEXT NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (code, version)
        );
        CREATE INDEX idx_wf_definitions_code
            ON workflow_definitions(code, status, version);
        CREATE TABLE workflow_states (
            id INTEGER PRIMARY KEY,
            definition_id INTEGER NOT NULL REFERENCES workflow_definitions(id),
            state_key TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            is_initial INTEGER NOT NULL DEFAULT 0,
            is_terminal INTEGER NOT NULL DEFAULT 0,
            sort INTEGER NOT NULL DEFAULT 0,
            UNIQUE (definition_id, state_key)
        );
        CREATE TABLE workflow_transitions (
            id INTEGER PRIMARY KEY,
            definition_id INTEGER NOT NULL REFERENCES workflow_definitions(id),
            from_state TEXT NOT NULL,
            to_state TEXT NOT NULL,
            action TEXT NOT NULL,
            guard_kind TEXT NOT NULL DEFAULT 'none',
            guard_value TEXT NOT NULL DEFAULT '',
            required_role TEXT NOT NULL DEFAULT '',
            UNIQUE (definition_id, from_state, action)
        );
        CREATE TABLE workflow_instances (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            definition_id INTEGER NOT NULL REFERENCES workflow_definitions(id),
            entity_kind TEXT NOT NULL,
            entity_code TEXT NOT NULL,
            current_state TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            started_by TEXT NOT NULL,
            started_at TEXT NOT NULL,
            due_at TEXT,
            priority TEXT NOT NULL DEFAULT 'normal',
            context TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_wf_instances_entity
            ON workflow_instances(entity_kind, entity_code, status);
        CREATE INDEX idx_wf_instances_state
            ON workflow_instances(status, current_state, due_at);
        CREATE TABLE workflow_events (
            id INTEGER PRIMARY KEY,
            instance_id INTEGER NOT NULL REFERENCES workflow_instances(id),
            action TEXT NOT NULL,
            from_state TEXT NOT NULL,
            to_state TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_wf_events_instance ON workflow_events(instance_id, id);
        CREATE TABLE approval_policies (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            min_amount_cents INTEGER NOT NULL DEFAULT 0,
            max_amount_cents INTEGER,
            required_approvals INTEGER NOT NULL DEFAULT 1,
            required_role TEXT NOT NULL DEFAULT '',
            sla_hours INTEGER NOT NULL DEFAULT 48,
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_approval_policies_kind
            ON approval_policies(kind, status, min_amount_cents);
        CREATE TABLE approval_requests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            entity_code TEXT NOT NULL,
            requested_by TEXT NOT NULL,
            amount_cents INTEGER NOT NULL DEFAULT 0,
            reason TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            required_approvals INTEGER NOT NULL DEFAULT 1,
            required_role TEXT NOT NULL DEFAULT '',
            sla_hours INTEGER NOT NULL DEFAULT 48,
            policy_code TEXT NOT NULL DEFAULT '',
            instance_code TEXT NOT NULL DEFAULT '',
            requested_at TEXT NOT NULL,
            decided_at TEXT,
            expires_on TEXT,
            applied INTEGER NOT NULL DEFAULT 0,
            apply_detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_approval_requests_status
            ON approval_requests(status, kind, requested_at);
        CREATE INDEX idx_approval_requests_entity
            ON approval_requests(kind, entity_code, status);
        CREATE TABLE approval_decisions (
            id INTEGER PRIMARY KEY,
            request_id INTEGER NOT NULL REFERENCES approval_requests(id),
            approver TEXT NOT NULL,
            decision TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT '',
            on_behalf_of TEXT NOT NULL DEFAULT '',
            decided_at TEXT NOT NULL,
            UNIQUE (request_id, approver)
        );
        CREATE TABLE delegations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            delegator TEXT NOT NULL,
            delegate TEXT NOT NULL,
            scope TEXT NOT NULL DEFAULT 'all',
            starts_on TEXT NOT NULL,
            ends_on TEXT NOT NULL,
            max_amount_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'active',
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_delegations_delegate
            ON delegations(delegate, status, starts_on, ends_on);
        CREATE INDEX idx_delegations_delegator
            ON delegations(delegator, status, starts_on, ends_on);
        CREATE TABLE sod_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            action_a TEXT NOT NULL,
            action_b TEXT NOT NULL,
            severity TEXT NOT NULL DEFAULT 'block',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_by TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        );
        CREATE TABLE sla_escalations (
            id INTEGER PRIMARY KEY,
            ref_kind TEXT NOT NULL,
            ref_code TEXT NOT NULL,
            level TEXT NOT NULL,
            escalated_to TEXT NOT NULL,
            at TEXT NOT NULL,
            acknowledged_by TEXT NOT NULL DEFAULT '',
            acknowledged_at TEXT,
            UNIQUE (ref_kind, ref_code, level)
        );
        CREATE INDEX idx_sla_escalations_ref ON sla_escalations(ref_kind, ref_code);
        """,
    ),
)
