"""Doctor checks for resilience: backups, drills, drift, growth.

The deep checks live in :mod:`linenloop.resilience_checks` as plain
functions returning check dicts (so the CLI can run them without the
whole doctor); this module is the health-report adapter, adding the
count-shaped checks that fit ``count_check`` directly.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check
from linenloop.resilience_checks import resilience_checks


def resilience_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "backup_records" not in table_set:
        return checks
    count_check(
        db,
        checks,
        "backup_records_failed",
        "SELECT COUNT(*) AS n FROM backup_records WHERE status = 'failed'",
        "no registered backup is marked failed",
        "{n} registered backup(s) marked failed verification",
    )
    count_check(
        db,
        checks,
        "backup_records_unhashed",
        "SELECT COUNT(*) AS n FROM backup_records"
        " WHERE status != 'pruned' AND (sha256 = '' OR size_bytes <= 0)",
        "every live backup record carries a hash and size",
        "{n} backup record(s) without a hash or size",
    )
    if "drill_runs" in table_set:
        count_check(
            db,
            checks,
            "drill_runs_failed_latest",
            "SELECT COUNT(*) AS n FROM drill_runs d WHERE d.result = 'fail'"
            " AND d.id = (SELECT MAX(id) FROM drill_runs WHERE backup_code = d.backup_code)",
            "the latest drill of every backup passed",
            "{n} backup(s) whose latest drill failed",
        )
    if "benchmark_runs" in table_set:
        count_check(
            db,
            checks,
            "benchmark_runs_over_budget_latest",
            "SELECT COUNT(*) AS n FROM benchmark_runs b WHERE b.status = 'fail'"
            " AND b.id = (SELECT MAX(id) FROM benchmark_runs WHERE name = b.name)",
            "the latest run of every benchmark is within budget",
            "{n} benchmark(s) whose latest run exceeded its budget",
        )
    checks.extend(resilience_checks(db))
    return checks
