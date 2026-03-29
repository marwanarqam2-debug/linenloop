"""Schema migration v70: data II -- warehouse exports, BI semantic
layer, data contracts.

Data I saved report definitions, ran data-quality rules and kept
slowly-changing-dimension history; it never shipped data anywhere,
never named a governed metric, and never promised a consumer
anything. This round adds that layer. Export targets and jobs map
allowlisted source columns (the report catalogue's datasets) onto
target columns with explicit type-coercion rules, run full or
incremental loads behind a watermark, and ledger every run with
its rendered payload, exact row and byte counts and a SHA-256
checksum, failures included, so a retry is a new attempt rather
than a rewritten past. The semantic layer defines dimensions and
metrics whose formulas range only over allowlisted measures, with
a second-person certification step and usage tracking, so a BI
tool reads governed definitions instead of reinventing them. Data
contracts bind a producer to a consumer over a dataset: schema
versions carry typed columns, publishing classifies every change
breaking or non-breaking and enforces the version bump that
classification demands, and freshness/completeness SLAs are
evaluated into check records and breach rows with a lifecycle.

Money stays integer USD cents (a ``cents`` target column is cents,
never a float of dollars), ratios are basis points, averages are
milli-units, and no REAL column exists anywhere in the round.
Producer, consumer and owner references are coded strings
validated in the domain; source datasets and columns come only
from the report catalogue allowlist, so identifiers in export and
metric queries are never operator-supplied text.
"""

from __future__ import annotations

WAREHOUSE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        70,
        """
        CREATE TABLE warehouse_targets (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            target_kind TEXT NOT NULL,
            format TEXT NOT NULL DEFAULT 'csv',
            destination TEXT NOT NULL,
            owner TEXT NOT NULL,
            retention_days INTEGER NOT NULL DEFAULT 365,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_targets_status
            ON warehouse_targets(status, target_kind);
        CREATE TABLE warehouse_jobs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            target_id INTEGER NOT NULL REFERENCES warehouse_targets(id),
            dataset TEXT NOT NULL,
            load_mode TEXT NOT NULL DEFAULT 'full',
            watermark_column TEXT NOT NULL DEFAULT '',
            watermark_value TEXT NOT NULL DEFAULT '',
            max_retries INTEGER NOT NULL DEFAULT 3,
            owner TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_jobs_target ON warehouse_jobs(target_id, status);
        CREATE INDEX idx_warehouse_jobs_dataset ON warehouse_jobs(dataset, status);
        CREATE TABLE warehouse_job_columns (
            id INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL REFERENCES warehouse_jobs(id),
            position INTEGER NOT NULL,
            source_column TEXT NOT NULL,
            target_column TEXT NOT NULL,
            source_type TEXT NOT NULL,
            target_type TEXT NOT NULL,
            coercion TEXT NOT NULL DEFAULT 'identity',
            nullable INTEGER NOT NULL DEFAULT 1,
            default_value TEXT NOT NULL DEFAULT '',
            UNIQUE (job_id, position),
            UNIQUE (job_id, target_column)
        );
        CREATE INDEX idx_warehouse_job_columns_job
            ON warehouse_job_columns(job_id, position);
        CREATE TABLE warehouse_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            job_id INTEGER NOT NULL REFERENCES warehouse_jobs(id),
            attempt INTEGER NOT NULL DEFAULT 1,
            retry_of_id INTEGER REFERENCES warehouse_runs(id),
            status TEXT NOT NULL DEFAULT 'succeeded',
            started_on TEXT NOT NULL,
            finished_on TEXT NOT NULL,
            row_count INTEGER NOT NULL DEFAULT 0,
            byte_count INTEGER NOT NULL DEFAULT 0,
            checksum TEXT NOT NULL DEFAULT '',
            watermark_from TEXT NOT NULL DEFAULT '',
            watermark_to TEXT NOT NULL DEFAULT '',
            payload TEXT NOT NULL DEFAULT '',
            error_text TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_runs_job ON warehouse_runs(job_id, status, id);
        CREATE TABLE warehouse_dimensions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            dataset TEXT NOT NULL,
            column_name TEXT NOT NULL,
            hierarchy_level INTEGER NOT NULL DEFAULT 1,
            owner TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (dataset, column_name)
        );
        CREATE INDEX idx_warehouse_dimensions_dataset
            ON warehouse_dimensions(dataset, status);
        CREATE TABLE warehouse_metrics (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            dataset TEXT NOT NULL,
            formula_kind TEXT NOT NULL,
            measure TEXT NOT NULL DEFAULT '',
            denominator_measure TEXT NOT NULL DEFAULT '',
            unit TEXT NOT NULL DEFAULT 'count',
            owner TEXT NOT NULL,
            description TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'draft',
            certified_by TEXT NOT NULL DEFAULT '',
            certified_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_metrics_dataset
            ON warehouse_metrics(dataset, status);
        CREATE TABLE warehouse_metric_dimensions (
            id INTEGER PRIMARY KEY,
            metric_id INTEGER NOT NULL REFERENCES warehouse_metrics(id),
            dimension_id INTEGER NOT NULL REFERENCES warehouse_dimensions(id),
            UNIQUE (metric_id, dimension_id)
        );
        CREATE INDEX idx_warehouse_metric_dims_metric
            ON warehouse_metric_dimensions(metric_id, dimension_id);
        CREATE TABLE warehouse_metric_usage (
            id INTEGER PRIMARY KEY,
            metric_id INTEGER NOT NULL REFERENCES warehouse_metrics(id),
            consumer TEXT NOT NULL,
            used_on TEXT NOT NULL,
            query_count INTEGER NOT NULL DEFAULT 0,
            rows_returned INTEGER NOT NULL DEFAULT 0,
            UNIQUE (metric_id, consumer, used_on)
        );
        CREATE INDEX idx_warehouse_metric_usage_metric
            ON warehouse_metric_usage(metric_id, used_on);
        CREATE TABLE warehouse_contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            producer TEXT NOT NULL,
            consumer TEXT NOT NULL,
            dataset TEXT NOT NULL,
            freshness_sla_hours INTEGER NOT NULL,
            completeness_min_bps INTEGER NOT NULL,
            owner TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_contracts_status
            ON warehouse_contracts(status, dataset);
        CREATE INDEX idx_warehouse_contracts_parties
            ON warehouse_contracts(producer, consumer);
        CREATE TABLE warehouse_contract_versions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES warehouse_contracts(id),
            major INTEGER NOT NULL,
            minor INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            compatibility TEXT NOT NULL DEFAULT '',
            breaking_count INTEGER NOT NULL DEFAULT 0,
            nonbreaking_count INTEGER NOT NULL DEFAULT 0,
            fingerprint TEXT NOT NULL DEFAULT '',
            published_by TEXT NOT NULL DEFAULT '',
            published_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (contract_id, major, minor)
        );
        CREATE INDEX idx_warehouse_versions_contract
            ON warehouse_contract_versions(contract_id, status, major, minor);
        CREATE TABLE warehouse_contract_columns (
            id INTEGER PRIMARY KEY,
            version_id INTEGER NOT NULL REFERENCES warehouse_contract_versions(id),
            position INTEGER NOT NULL,
            column_name TEXT NOT NULL,
            column_type TEXT NOT NULL,
            nullable INTEGER NOT NULL DEFAULT 1,
            is_key INTEGER NOT NULL DEFAULT 0,
            UNIQUE (version_id, position),
            UNIQUE (version_id, column_name)
        );
        CREATE INDEX idx_warehouse_contract_columns_version
            ON warehouse_contract_columns(version_id, position);
        CREATE TABLE warehouse_compatibility_changes (
            id INTEGER PRIMARY KEY,
            version_id INTEGER NOT NULL REFERENCES warehouse_contract_versions(id),
            column_name TEXT NOT NULL,
            change_kind TEXT NOT NULL,
            breaking INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT '',
            UNIQUE (version_id, column_name, change_kind)
        );
        CREATE INDEX idx_warehouse_compat_version
            ON warehouse_compatibility_changes(version_id, breaking);
        CREATE TABLE warehouse_contract_checks (
            id INTEGER PRIMARY KEY,
            contract_id INTEGER NOT NULL REFERENCES warehouse_contracts(id),
            version_id INTEGER REFERENCES warehouse_contract_versions(id),
            checked_at TEXT NOT NULL,
            last_delivery_at TEXT NOT NULL,
            freshness_hours INTEGER NOT NULL DEFAULT 0,
            rows_expected INTEGER NOT NULL DEFAULT 0,
            rows_received INTEGER NOT NULL DEFAULT 0,
            completeness_bps INTEGER NOT NULL DEFAULT 0,
            verdict TEXT NOT NULL DEFAULT 'pass',
            breach_count INTEGER NOT NULL DEFAULT 0,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_checks_contract
            ON warehouse_contract_checks(contract_id, checked_at);
        CREATE TABLE warehouse_breaches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES warehouse_contracts(id),
            check_id INTEGER REFERENCES warehouse_contract_checks(id),
            kind TEXT NOT NULL,
            observed_value INTEGER NOT NULL DEFAULT 0,
            threshold_value INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            detected_on TEXT NOT NULL,
            acknowledged_by TEXT NOT NULL DEFAULT '',
            resolved_by TEXT NOT NULL DEFAULT '',
            resolved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_warehouse_breaches_contract
            ON warehouse_breaches(contract_id, status, kind);
        """,
    ),
)
