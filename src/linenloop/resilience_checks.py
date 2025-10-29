"""Doctor-style resilience checks as plain functions.

Each check returns the ``{name, status, detail}`` dict the health
report renders, with status ok/warn/fail. They are functions rather
than one monolith so the CLI can run them alone (``scale checks``)
and the integrator can wire the same list into ``health_report``
without a second implementation drifting from the first.

The export-spec drift check is the key one: every user table must be
in the export spec's ``TABLES`` or on the explicit exclusion list,
every exported table must exist, and every exported column must
exist on its table. A table added by a migration but not the export
spec is data that silently stops travelling with backups -- exactly
the failure that is only discovered during a restore.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from linenloop import backup_drill_runs, backup_retention, benchmarks
from linenloop.db import Database
from linenloop.export_spec import TABLES
from linenloop.health_common import check
from linenloop.resilience_common import (
    SYSTEM_TABLES,
    db_bytes,
    fk_index_gaps,
    fragmentation_bps,
    table_columns,
    user_tables,
    wal_bytes,
)

# Tables deliberately not exported. Anything else missing from the
# export spec is drift, not a decision: add it to the spec or name
# it here with a reason in the same commit.
EXPORT_EXCLUDED = frozenset({"schema_version", "sqlite_stat1", "sqlite_stat4"})


def export_drift(db: Database) -> dict[str, Any]:
    """Tables/columns where the live schema and export spec disagree."""
    live = set(user_tables(db)) | (SYSTEM_TABLES & set(_all_tables(db)))
    exported = set(TABLES)
    unexported = sorted(live - exported - EXPORT_EXCLUDED)
    missing = sorted(exported - live)
    column_drift: list[dict[str, Any]] = []
    for name in sorted(exported & live):
        actual = set(table_columns(db, name))
        absent = sorted(set(TABLES[name]) - actual)
        if absent:
            column_drift.append({"table": name, "missing_columns": absent})
    return {
        "unexported_tables": unexported,
        "missing_tables": missing,
        "column_drift": column_drift,
        "ok": not unexported and not missing and not column_drift,
    }


def _all_tables(db: Database) -> list[str]:
    rows = db.query("SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")
    return [str(row["name"]) for row in rows]


def export_drift_check(db: Database) -> dict[str, Any]:
    drift = export_drift(db)
    if drift["ok"]:
        return check("export_spec_drift", "ok", "every user table is in the export spec")
    parts: list[str] = []
    if drift["unexported_tables"]:
        parts.append("not exported: " + ", ".join(drift["unexported_tables"]))
    if drift["missing_tables"]:
        parts.append("exported but absent: " + ", ".join(drift["missing_tables"]))
    if drift["column_drift"]:
        parts.append(
            "missing columns: "
            + ", ".join(
                f"{entry['table']}.{','.join(entry['missing_columns'])}"
                for entry in drift["column_drift"]
            )
        )
    return check("export_spec_drift", "fail", "; ".join(parts))


def backup_freshness_check(db: Database, max_age_days: int = 2) -> dict[str, Any]:
    if "backup_records" not in user_tables(db):
        return check("backup_freshness", "warn", "backup registry not present yet")
    freshness = backup_retention.backup_freshness(db, max_age_days)
    if not freshness["latest_code"]:
        return check("backup_freshness", "fail", "no backup has been registered")
    if freshness["stale"]:
        return check(
            "backup_freshness",
            "fail",
            f"newest backup {freshness['latest_code']} is {freshness['age_days']}d old"
            f" (limit {max_age_days}d)",
        )
    return check(
        "backup_freshness",
        "ok",
        f"newest backup {freshness['latest_code']} is {freshness['age_days']}d old",
    )


def drill_recency_check(db: Database, max_age_days: int = 30) -> dict[str, Any]:
    if "drill_runs" not in user_tables(db):
        return check("drill_recency", "warn", "drill registry not present yet")
    status = backup_drill_runs.drill_status(db, max_age_days)
    if not status["last_successful_drill"]:
        return check("drill_recency", "fail", "no restore drill has ever passed")
    if status["overdue"]:
        return check(
            "drill_recency",
            "warn",
            f"last successful drill {status['last_successful_drill']}"
            f" is {status['age_days']}d old (limit {max_age_days}d)",
        )
    return check(
        "drill_recency",
        "ok",
        f"last successful drill {status['last_successful_drill']} is {status['age_days']}d old",
    )


def fragmentation_check(db: Database) -> dict[str, Any]:
    bps = fragmentation_bps(db)
    if bps >= 2000:
        return check("fragmentation", "warn", f"freelist is {bps} bps of pages; vacuum advised")
    return check("fragmentation", "ok", f"freelist is {bps} bps of pages")


def wal_size_check(db: Database) -> dict[str, Any]:
    wal = wal_bytes(db)
    if wal > 16 * 1024 * 1024:
        return check("wal_size", "warn", f"WAL sidecar is {wal} bytes; checkpoint advised")
    return check("wal_size", "ok", f"WAL sidecar is {wal} bytes")


def fk_index_check(db: Database) -> dict[str, Any]:
    gaps = fk_index_gaps(db)
    if gaps:
        named = ", ".join(f"{gap['table']}.{gap['column']}" for gap in gaps[:10])
        return check(
            "fk_index_coverage", "warn", f"{len(gaps)} FK column(s) without an index: {named}"
        )
    return check("fk_index_coverage", "ok", "every foreign-key column leads an index")


def audit_growth_check(db: Database, warn_rows: int = 100000) -> dict[str, Any]:
    """Audit log size: unbounded growth is a scale problem in waiting."""
    row = db.query_one("SELECT COUNT(*) AS n FROM audit_log")
    rows = int(row["n"]) if row else 0
    oldest = db.query_one("SELECT MIN(created_at) AS first_at FROM audit_log")
    first_at = str(oldest["first_at"]) if oldest and oldest["first_at"] else ""
    if rows >= warn_rows:
        return check(
            "audit_log_growth",
            "warn",
            f"audit log holds {rows} rows since {first_at}; plan archival",
        )
    return check("audit_log_growth", "ok", f"audit log holds {rows} rows")


def database_size_check(db: Database, warn_bytes: int = 2 * 1024 * 1024 * 1024) -> dict[str, Any]:
    size = db_bytes(db)
    if size >= warn_bytes:
        return check("database_size", "warn", f"database is {size} bytes")
    return check("database_size", "ok", f"database is {size} bytes")


def resilience_checks(
    db: Database,
    backup_max_age_days: int = 2,
    drill_max_age_days: int = 30,
    as_of: datetime | None = None,
) -> list[dict[str, Any]]:
    """Every resilience check, in operator-priority order.

    ``as_of`` is accepted for callers that pin time in tests; the
    freshness checks read the wall clock through their own defaults
    unless a future caller threads it through, so it is recorded in
    the summary check rather than silently ignored.
    """
    checks = [
        export_drift_check(db),
        backup_freshness_check(db, backup_max_age_days),
        drill_recency_check(db, drill_max_age_days),
        maintenance_recency_check(db),
        benchmark_regression_check(db),
        fragmentation_check(db),
        wal_size_check(db),
        fk_index_check(db),
        audit_growth_check(db),
        database_size_check(db),
    ]
    if as_of is not None:
        checks.append(check("resilience_as_of", "ok", as_of.astimezone(timezone.utc).isoformat()))
    return checks


def checks_summary(checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Overall status: fail beats warn beats ok, counts alongside."""
    statuses = [str(entry["status"]) for entry in checks]
    overall = "fail" if "fail" in statuses else "warn" if "warn" in statuses else "ok"
    return {
        "status": overall,
        "ok": statuses.count("ok"),
        "warn": statuses.count("warn"),
        "fail": statuses.count("fail"),
        "checks": checks,
    }


def maintenance_recency_check(db: Database, max_age_days: int = 90) -> dict[str, Any]:
    """Analyse/vacuum recency: planner stats and space need tending."""
    if "maintenance_runs" not in user_tables(db):
        return check("maintenance_recency", "warn", "maintenance registry not present yet")
    row = db.query_one(
        "SELECT op, ran_at FROM maintenance_runs WHERE op IN ('analyse', 'vacuum')"
        " ORDER BY ran_at DESC, id DESC LIMIT 1"
    )
    if row is None:
        return check("maintenance_recency", "warn", "analyse/vacuum has never run")
    age = (datetime.now(timezone.utc) - _parse(str(row["ran_at"]))).days
    if age > max_age_days:
        return check(
            "maintenance_recency",
            "warn",
            f"last {row['op']} was {age}d ago (limit {max_age_days}d)",
        )
    return check("maintenance_recency", "ok", f"last {row['op']} was {age}d ago")


def _parse(moment: str) -> datetime:
    parsed = datetime.fromisoformat(moment)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def benchmark_regression_check(db: Database) -> dict[str, Any]:
    """Any benchmark whose latest median regressed >20% or bust budget."""
    if "benchmark_runs" not in user_tables(db):
        return check("benchmark_regressions", "warn", "benchmark registry not present yet")
    comparisons = benchmarks.compare_all(db)
    if not comparisons:
        return check("benchmark_regressions", "warn", "no benchmark runs recorded")
    regressed = [str(row["name"]) for row in comparisons if row["regression"]]
    over_budget = [str(row["name"]) for row in comparisons if row["status"] == "fail"]
    if regressed or over_budget:
        parts = []
        if regressed:
            parts.append("regressed: " + ", ".join(regressed))
        if over_budget:
            parts.append("over budget: " + ", ".join(over_budget))
        return check("benchmark_regressions", "warn", "; ".join(parts))
    return check("benchmark_regressions", "ok", f"{len(comparisons)} benchmark(s) within budget")
