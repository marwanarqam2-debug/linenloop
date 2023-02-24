"""Resilience tables. Composed into the snapshot spec.

Backup records and drill/maintenance/benchmark history travel with an
export on purpose: restoring into a fresh database should not erase
the evidence of how the old one was looked after. ``drill_runs``
references ``backup_records`` by code, so backups are declared first.
"""

from __future__ import annotations

TABLES: dict[str, tuple[str, ...]] = {
    "backup_records": (
        "id",
        "code",
        "kind",
        "path",
        "created_at",
        "actor",
        "size_bytes",
        "sha256",
        "schema_version",
        "table_counts",
        "status",
    ),
    "drill_runs": (
        "id",
        "code",
        "backup_code",
        "ran_at",
        "actor",
        "result",
        "checks",
        "duration_ms",
    ),
    "maintenance_runs": (
        "id",
        "code",
        "op",
        "actor",
        "ran_at",
        "duration_ms",
        "before_bytes",
        "after_bytes",
        "detail",
    ),
    "benchmark_budgets": ("name", "budget_ms_milli", "actor", "updated_at"),
    "benchmark_runs": (
        "id",
        "code",
        "name",
        "ran_at",
        "actor",
        "rows_in_db",
        "iterations",
        "min_ms_milli",
        "median_ms_milli",
        "p95_ms_milli",
        "max_ms_milli",
        "budget_ms_milli",
        "status",
    ),
    "scale_snapshots": ("id", "code", "taken_at", "actor", "counts", "db_bytes"),
    "load_fixture_runs": ("id", "code", "scale", "seed", "actor", "ran_at", "counts"),
}
