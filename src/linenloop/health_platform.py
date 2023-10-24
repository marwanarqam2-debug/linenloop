"""Doctor checks for the platform round.

The invariants are the ones the domain modules enforce on write --
run counts that add up, active jobs with a next occurrence, applied
change sets with no conflict items, manifest hashes that are
hashes. States an operator should clear but that corrupt nothing
(dead-lettered runs, expired locks, refused hook runs, partial
imports) are warnings, matching the convention in
:mod:`linenloop.health_common`.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def platform_health_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "plugins" in table_set:
        count_check(
            db,
            checks,
            "plugins_manifest_hash_shape",
            "SELECT COUNT(*) AS n FROM plugins WHERE length(manifest_sha256) != 64",
            "every plugin manifest carries a SHA-256 hash",
            "{n} plugin(s) without a well-formed manifest hash",
        )
        count_check(
            db,
            checks,
            "plugins_enabled_without_capabilities",
            "SELECT COUNT(*) AS n FROM plugins WHERE status = 'enabled' AND capabilities = '[]'",
            "every enabled plugin declares a capability",
            "{n} enabled plugin(s) declare no capability",
            status="warn",
        )
    if "plugin_hook_runs" in table_set:
        count_check(
            db,
            checks,
            "plugin_hook_runs_refused",
            "SELECT COUNT(*) AS n FROM plugin_hook_runs WHERE status = 'refused'",
            "no plugin hook run has been refused",
            "{n} refused plugin hook run(s) on record",
            status="warn",
        )
    if "connector_runs" in table_set:
        count_check(
            db,
            checks,
            "connector_runs_counts_add_up",
            "SELECT COUNT(*) AS n FROM connector_runs WHERE rows_ok + rows_failed != rows_total",
            "every connector run's row counts add up",
            "{n} connector run(s) whose row counts do not add up",
        )
        count_check(
            db,
            checks,
            "connector_runs_partial",
            "SELECT COUNT(*) AS n FROM connector_runs WHERE status = 'partial'",
            "no connector run partially applied",
            "{n} connector run(s) partially applied; check row errors",
            status="warn",
        )
    if "jobs" in table_set:
        count_check(
            db,
            checks,
            "jobs_active_without_next_run",
            "SELECT COUNT(*) AS n FROM jobs WHERE status = 'active' AND next_run_at IS NULL",
            "every active job has a next occurrence",
            "{n} active job(s) with no next occurrence",
        )
        count_check(
            db,
            checks,
            "jobs_attempt_bounds",
            "SELECT COUNT(*) AS n FROM jobs"
            " WHERE max_attempts NOT BETWEEN 1 AND 10 OR backoff_seconds < 1",
            "every job's retry bounds are sane",
            "{n} job(s) with out-of-bounds retry settings",
        )
    if "job_runs" in table_set:
        count_check(
            db,
            checks,
            "job_runs_dead_lettered",
            "SELECT COUNT(*) AS n FROM job_runs WHERE status = 'dead'",
            "no job run is dead-lettered",
            "{n} dead-lettered job run(s) waiting for a human",
            status="warn",
        )
        count_check(
            db,
            checks,
            "job_runs_expired_locks",
            "SELECT COUNT(*) AS n FROM job_runs WHERE status = 'running'"
            " AND lock_expires_at IS NOT NULL"
            " AND lock_expires_at < strftime('%Y-%m-%dT%H:%M:%S', 'now')",
            "no running job run holds an expired lock",
            "{n} running job run(s) with expired locks (worker died?)",
            status="warn",
        )
        count_check(
            db,
            checks,
            "job_runs_attempts_exceed_max",
            "SELECT COUNT(*) AS n FROM job_runs r JOIN jobs j ON j.id = r.job_id"
            " WHERE r.attempt > j.max_attempts",
            "no job run attempted beyond its job's maximum",
            "{n} job run(s) attempted beyond the maximum",
        )
    if "config_change_sets" in table_set:
        count_check(
            db,
            checks,
            "config_applied_without_stamp",
            "SELECT COUNT(*) AS n FROM config_change_sets"
            " WHERE status = 'applied' AND applied_at IS NULL",
            "every applied change set carries its apply stamp",
            "{n} applied change set(s) without an apply stamp",
        )
        count_check(
            db,
            checks,
            "config_applied_with_conflicts",
            "SELECT COUNT(*) AS n FROM config_change_sets s"
            " JOIN config_change_items i ON i.change_set_id = s.id"
            " WHERE s.status = 'applied' AND i.action = 'conflict'",
            "no applied change set contains conflict items",
            "{n} conflict item(s) inside applied change sets",
        )
    if "diagnostics_bundles" in table_set:
        count_check(
            db,
            checks,
            "diagnostics_bundle_hash_shape",
            "SELECT COUNT(*) AS n FROM diagnostics_bundles WHERE length(document_sha256) != 64",
            "every diagnostics bundle carries a SHA-256 hash",
            "{n} diagnostics bundle(s) without a well-formed hash",
        )
    return checks
