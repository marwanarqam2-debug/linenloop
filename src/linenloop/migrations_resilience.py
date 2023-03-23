"""Schema migration v28: resilience and scale bookkeeping.

A backup nobody has registered, verified or drilled is a hope, not a
backup: ``backup_records`` pins each backup/export file to its hash,
size, schema version and per-table counts at registration time, and
``drill_runs`` records every restore rehearsal against it.
``maintenance_runs``, ``benchmark_runs`` and ``scale_snapshots`` give
the same treatment to database maintenance, performance budgets and
growth tracking, so "is it getting slower / bigger / more fragile"
is answered from records rather than memory. ``load_fixture_runs``
marks databases seeded with generated load data, so fixture rows are
never mistaken for operational history.
"""

from __future__ import annotations

RESILIENCE_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        28,
        """
        CREATE TABLE backup_records (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL,
            path TEXT NOT NULL,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            size_bytes INTEGER NOT NULL,
            sha256 TEXT NOT NULL,
            schema_version INTEGER NOT NULL,
            table_counts TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'registered'
        );
        CREATE INDEX idx_backup_records_created ON backup_records(created_at, kind);
        CREATE TABLE drill_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            backup_code TEXT NOT NULL REFERENCES backup_records(code),
            ran_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            result TEXT NOT NULL,
            checks TEXT NOT NULL DEFAULT '{}',
            duration_ms INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX idx_drill_runs_backup ON drill_runs(backup_code, ran_at);
        CREATE TABLE maintenance_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            op TEXT NOT NULL,
            actor TEXT NOT NULL,
            ran_at TEXT NOT NULL,
            duration_ms INTEGER NOT NULL DEFAULT 0,
            before_bytes INTEGER NOT NULL DEFAULT 0,
            after_bytes INTEGER NOT NULL DEFAULT 0,
            detail TEXT NOT NULL DEFAULT '{}'
        );
        CREATE INDEX idx_maintenance_runs_op ON maintenance_runs(op, ran_at);
        CREATE TABLE benchmark_budgets (
            name TEXT PRIMARY KEY,
            budget_ms_milli INTEGER NOT NULL,
            actor TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE benchmark_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            ran_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            rows_in_db INTEGER NOT NULL DEFAULT 0,
            iterations INTEGER NOT NULL,
            min_ms_milli INTEGER NOT NULL DEFAULT 0,
            median_ms_milli INTEGER NOT NULL DEFAULT 0,
            p95_ms_milli INTEGER NOT NULL DEFAULT 0,
            max_ms_milli INTEGER NOT NULL DEFAULT 0,
            budget_ms_milli INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'pass'
        );
        CREATE INDEX idx_benchmark_runs_name ON benchmark_runs(name, ran_at);
        CREATE TABLE scale_snapshots (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            taken_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            counts TEXT NOT NULL DEFAULT '{}',
            db_bytes INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE load_fixture_runs (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            scale TEXT NOT NULL,
            seed INTEGER NOT NULL,
            actor TEXT NOT NULL,
            ran_at TEXT NOT NULL,
            counts TEXT NOT NULL DEFAULT '{}'
        );
        """,
    ),
)
