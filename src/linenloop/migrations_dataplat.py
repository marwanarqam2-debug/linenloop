"""Schema migration v26: data platform (reports, quality, SCD).

Report definitions store their validated JSON beside the dataset key
so the runner can re-validate against the catalogue at run time.
Schedules and runs are separate tables because a run is history: it
keeps the definition and schedule it came from, the file it wrote and
the error it hit, even after the schedule is paused. Data-quality
rules carry their kind-specific parameters as JSON for the same
reason definitions do -- the shape is validated in code against an
allowlist, and a column per parameter would be mostly NULLs.
Quarantine rows point at the run that found them, and SCD history is
one interval table for every tracked attribute.
"""

from __future__ import annotations

DATAPLAT_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        26,
        """
        CREATE TABLE report_definitions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            dataset TEXT NOT NULL,
            definition TEXT NOT NULL,
            owner TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            version INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX idx_report_definitions_dataset
            ON report_definitions(dataset, status);
        CREATE TABLE report_schedules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            definition_id INTEGER NOT NULL REFERENCES report_definitions(id),
            cadence TEXT NOT NULL,
            weekday INTEGER,
            day_of_month INTEGER,
            hour INTEGER NOT NULL DEFAULT 6,
            format TEXT NOT NULL DEFAULT 'csv',
            recipients TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            last_run_at TEXT,
            next_run_at TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_report_schedules_due
            ON report_schedules(status, next_run_at);
        CREATE TABLE report_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            schedule_id INTEGER REFERENCES report_schedules(id),
            definition_id INTEGER NOT NULL REFERENCES report_definitions(id),
            ran_at TEXT NOT NULL,
            rows INTEGER NOT NULL DEFAULT 0,
            format TEXT NOT NULL,
            output_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL,
            error TEXT NOT NULL DEFAULT '',
            duration_ms INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_report_runs_definition
            ON report_runs(definition_id, ran_at);
        CREATE TABLE dq_rules (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            table_name TEXT NOT NULL,
            column_name TEXT NOT NULL DEFAULT '',
            params TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_dq_rules_table ON dq_rules(table_name, status);
        CREATE TABLE dq_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            rule_id INTEGER NOT NULL REFERENCES dq_rules(id),
            ran_at TEXT NOT NULL,
            checked INTEGER NOT NULL DEFAULT 0,
            violations INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX idx_dq_runs_rule ON dq_runs(rule_id, ran_at);
        CREATE TABLE dq_quarantine (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES dq_runs(id),
            table_name TEXT NOT NULL,
            row_id INTEGER NOT NULL,
            reason TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL,
            decided_by TEXT NOT NULL DEFAULT '',
            decided_at TEXT
        );
        CREATE INDEX idx_dq_quarantine_status
            ON dq_quarantine(status, table_name);
        CREATE TABLE scd_history (
            id INTEGER PRIMARY KEY,
            entity_kind TEXT NOT NULL,
            entity_code TEXT NOT NULL,
            attribute TEXT NOT NULL,
            old_value TEXT,
            new_value TEXT,
            effective_from TEXT NOT NULL,
            effective_to TEXT,
            changed_by TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'snapshot',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_scd_entity
            ON scd_history(entity_kind, entity_code, attribute, effective_from);
        CREATE INDEX idx_scd_open
            ON scd_history(entity_kind, effective_to);
        """,
    ),
)
