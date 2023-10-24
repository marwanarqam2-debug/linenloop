"""Schema migration v39: platform bookkeeping.

Plugins, connectors, jobs, configuration change sets and
diagnostics bundles are all *declared data plus a run history*:
nothing here stores code to execute, a credential to present, or a
path to open later. Manifests, mappings and documents are stored
as canonical JSON with their SHA-256 beside them, so what was
approved can be re-derived and compared byte for byte. Runs carry
their outcome (counts, errors, idempotency keys) as rows, because
"the import half-worked last Tuesday" must be answerable from
records, not from whoever was on shift.
"""

from __future__ import annotations

PLATFORM_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        39,
        """
        CREATE TABLE plugins (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            version TEXT NOT NULL,
            api_version TEXT NOT NULL,
            publisher TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            manifest TEXT NOT NULL,
            manifest_sha256 TEXT NOT NULL,
            capabilities TEXT NOT NULL DEFAULT '[]',
            permissions TEXT NOT NULL DEFAULT '[]',
            hooks TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'registered',
            registered_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            enabled_at TEXT,
            disabled_at TEXT
        );
        CREATE INDEX idx_plugins_status ON plugins(status, code);
        CREATE TABLE plugin_lifecycle_events (
            id INTEGER PRIMARY KEY,
            plugin_id INTEGER NOT NULL REFERENCES plugins(id),
            action TEXT NOT NULL,
            from_status TEXT NOT NULL DEFAULT '',
            to_status TEXT NOT NULL,
            actor TEXT NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_plugin_events_plugin
            ON plugin_lifecycle_events(plugin_id, id);
        CREATE TABLE plugin_hook_runs (
            id INTEGER PRIMARY KEY,
            plugin_id INTEGER NOT NULL REFERENCES plugins(id),
            hook_name TEXT NOT NULL,
            event_kind TEXT NOT NULL,
            transform TEXT NOT NULL,
            input_sha256 TEXT NOT NULL,
            output TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_plugin_hook_runs_plugin
            ON plugin_hook_runs(plugin_id, id);
        CREATE TABLE connectors (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            target_entity TEXT NOT NULL,
            source_format TEXT NOT NULL,
            mapping TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_connectors_status ON connectors(status, code);
        CREATE TABLE connector_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            connector_id INTEGER NOT NULL REFERENCES connectors(id),
            mode TEXT NOT NULL,
            source_name TEXT NOT NULL DEFAULT '',
            source_sha256 TEXT NOT NULL,
            status TEXT NOT NULL,
            rows_total INTEGER NOT NULL DEFAULT 0,
            rows_ok INTEGER NOT NULL DEFAULT 0,
            rows_failed INTEGER NOT NULL DEFAULT 0,
            summary TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL
        );
        CREATE INDEX idx_connector_runs_connector
            ON connector_runs(connector_id, id);
        CREATE TABLE connector_row_errors (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES connector_runs(id),
            row_number INTEGER NOT NULL,
            field TEXT NOT NULL DEFAULT '',
            message TEXT NOT NULL,
            UNIQUE (run_id, row_number, field, message)
        );
        CREATE INDEX idx_connector_row_errors_run
            ON connector_row_errors(run_id, row_number);
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            handler_kind TEXT NOT NULL,
            params TEXT NOT NULL DEFAULT '{}',
            schedule TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            max_attempts INTEGER NOT NULL DEFAULT 3,
            backoff_seconds INTEGER NOT NULL DEFAULT 60,
            overlap_policy TEXT NOT NULL DEFAULT 'skip',
            next_run_at TEXT,
            last_run_at TEXT,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_jobs_due ON jobs(status, next_run_at);
        CREATE TABLE job_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL REFERENCES jobs(id),
            scheduled_for TEXT NOT NULL,
            idempotency_key TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL DEFAULT 'queued',
            attempt INTEGER NOT NULL DEFAULT 0,
            available_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            locked_by TEXT NOT NULL DEFAULT '',
            lock_expires_at TEXT,
            result TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_job_runs_job ON job_runs(job_id, status, available_at);
        CREATE INDEX idx_job_runs_status ON job_runs(status, available_at);
        CREATE TABLE config_exports (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tenant_code TEXT NOT NULL DEFAULT '',
            format_version INTEGER NOT NULL,
            document TEXT NOT NULL,
            document_sha256 TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE config_change_sets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            tenant_code TEXT NOT NULL DEFAULT '',
            document TEXT NOT NULL,
            document_sha256 TEXT NOT NULL,
            base_sha256 TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'planned',
            summary TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL,
            applied_at TEXT,
            applied_by TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX idx_config_change_sets_status
            ON config_change_sets(status, id);
        CREATE TABLE config_change_items (
            id INTEGER PRIMARY KEY,
            change_set_id INTEGER NOT NULL REFERENCES config_change_sets(id),
            section TEXT NOT NULL,
            entity_key TEXT NOT NULL,
            action TEXT NOT NULL,
            before_value TEXT NOT NULL DEFAULT '',
            after_value TEXT NOT NULL DEFAULT '',
            reason TEXT NOT NULL DEFAULT '',
            UNIQUE (change_set_id, section, entity_key)
        );
        CREATE INDEX idx_config_change_items_set
            ON config_change_items(change_set_id, section, entity_key);
        CREATE TABLE diagnostics_bundles (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            health_status TEXT NOT NULL,
            document TEXT NOT NULL,
            document_sha256 TEXT NOT NULL,
            redaction_count INTEGER NOT NULL DEFAULT 0,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        """,
    ),
)
