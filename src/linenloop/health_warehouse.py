"""Doctor checks for the warehouse round.

Failures are broken invariants the domain enforces on write --
incremental jobs without a watermark column, active jobs with no
column mappings, succeeded runs whose byte count or checksum
shape disagrees with the stored payload, failed runs carrying a
payload or no error, retries that do not chain to an earlier
attempt, metrics whose formula names measures inconsistently or
that were certified by their author, dimension links crossing
datasets, contracts promising themselves or activating without a
published schema, published versions whose change counts disagree
with their classified changes or whose publisher drafted them,
SLA checks whose verdict disagrees with their breach count, and
breaches resolved by their detector or before detection.
Warnings are states an operator should clear: draft jobs and
metrics, paused targets, stale certified metrics are the
overview's concern, open breaches and unpublished versions.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "warehouse_targets",
        "warehouse_target_terms",
        "SELECT COUNT(*) AS n FROM warehouse_targets"
        " WHERE target_kind NOT IN ('warehouse', 'lake', 'bi', 'file')"
        " OR format NOT IN ('csv', 'jsonl') OR retention_days <= 0",
        "targets carry possible kinds, formats and retention",
        "{n} export target(s) with impossible terms",
    ),
    fail(
        "warehouse_jobs",
        "warehouse_job_terms",
        "SELECT COUNT(*) AS n FROM warehouse_jobs"
        " WHERE load_mode NOT IN ('full', 'incremental') OR max_retries < 0"
        " OR (load_mode = 'incremental' AND watermark_column = '')"
        " OR (status = 'active' AND NOT EXISTS"
        "     (SELECT 1 FROM warehouse_job_columns c WHERE c.job_id = warehouse_jobs.id))",
        "jobs are possible and active jobs carry column mappings",
        "{n} export job(s) with impossible terms or no mappings",
    ),
    fail(
        "warehouse_job_columns",
        "warehouse_job_column_terms",
        "SELECT COUNT(*) AS n FROM warehouse_job_columns"
        " WHERE position <= 0 OR nullable NOT IN (0, 1)"
        " OR target_type NOT IN ('integer', 'cents', 'milli', 'text', 'date')"
        " OR (target_type = 'cents' AND source_column NOT LIKE '%\\_cents' ESCAPE '\\')",
        "column mappings carry possible types and cents only from cents",
        "{n} column mapping(s) with impossible terms",
    ),
    fail(
        "warehouse_runs",
        "warehouse_run_ledger",
        "SELECT COUNT(*) AS n FROM warehouse_runs"
        " WHERE attempt < 1 OR row_count < 0 OR byte_count < 0"
        " OR finished_on < started_on"
        " OR (status = 'succeeded' AND (LENGTH(checksum) <> 64 OR error_text <> ''"
        "     OR byte_count <> LENGTH(CAST(payload AS BLOB))))"
        " OR (status = 'failed' AND (error_text = '' OR payload <> ''"
        "     OR checksum <> '' OR watermark_to <> watermark_from))",
        "run ledgers reconcile payload, bytes, checksum and outcome",
        "{n} export run(s) whose ledger does not reconcile",
    ),
    fail(
        "warehouse_runs",
        "warehouse_run_retry_chain",
        "SELECT COUNT(*) AS n FROM warehouse_runs r"
        " LEFT JOIN warehouse_runs p ON p.id = r.retry_of_id"
        " WHERE (r.attempt = 1 AND r.retry_of_id IS NOT NULL)"
        " OR (r.attempt > 1 AND (p.id IS NULL OR p.job_id <> r.job_id"
        "     OR p.status <> 'failed' OR p.attempt <> r.attempt - 1))",
        "retries chain to the failed attempt before them",
        "{n} export run(s) with a broken retry chain",
    ),
    fail(
        "warehouse_dimensions",
        "warehouse_dimension_terms",
        "SELECT COUNT(*) AS n FROM warehouse_dimensions"
        " WHERE hierarchy_level < 1 OR hierarchy_level > 5",
        "dimensions sit at possible hierarchy levels",
        "{n} dimension(s) at impossible hierarchy levels",
    ),
    fail(
        "warehouse_metrics",
        "warehouse_metric_formula",
        "SELECT COUNT(*) AS n FROM warehouse_metrics"
        " WHERE formula_kind NOT IN ('sum', 'count', 'average', 'min', 'max', 'ratio_bps')"
        " OR version < 1"
        " OR (formula_kind = 'count' AND (measure <> '' OR denominator_measure <> ''))"
        " OR (formula_kind IN ('sum', 'average', 'min', 'max')"
        "     AND (measure = '' OR denominator_measure <> ''))"
        " OR (formula_kind = 'ratio_bps' AND (measure = ''"
        "     OR denominator_measure = '' OR denominator_measure = measure))",
        "metric formulas name their measures consistently",
        "{n} metric(s) with inconsistent formulas",
    ),
    fail(
        "warehouse_metrics",
        "warehouse_metric_certification",
        "SELECT COUNT(*) AS n FROM warehouse_metrics"
        " WHERE status = 'certified' AND (certified_by = '' OR certified_on = ''"
        " OR LOWER(certified_by) = LOWER(created_by))",
        "metrics are certified by a second person, dated",
        "{n} metric(s) certified by their author or undated",
    ),
    fail(
        "warehouse_metric_dimensions",
        "warehouse_metric_dimension_dataset",
        "SELECT COUNT(*) AS n FROM warehouse_metric_dimensions md"
        " JOIN warehouse_metrics m ON m.id = md.metric_id"
        " JOIN warehouse_dimensions d ON d.id = md.dimension_id"
        " WHERE m.dataset <> d.dataset",
        "metrics slice only by dimensions of their own dataset",
        "{n} metric dimension link(s) crossing datasets",
    ),
    fail(
        "warehouse_metric_usage",
        "warehouse_metric_usage_terms",
        "SELECT COUNT(*) AS n FROM warehouse_metric_usage"
        " WHERE query_count <= 0 OR rows_returned < 0",
        "usage rows carry positive query counts",
        "{n} usage row(s) with impossible counts",
    ),
    fail(
        "warehouse_contracts",
        "warehouse_contract_terms",
        "SELECT COUNT(*) AS n FROM warehouse_contracts"
        " WHERE LOWER(producer) = LOWER(consumer)"
        " OR freshness_sla_hours < 1 OR freshness_sla_hours > 8760"
        " OR completeness_min_bps < 1 OR completeness_min_bps > 10000"
        " OR (status IN ('active', 'deprecated') AND NOT EXISTS"
        "     (SELECT 1 FROM warehouse_contract_versions v"
        "      WHERE v.contract_id = warehouse_contracts.id"
        "        AND v.status IN ('published', 'superseded')))",
        "contracts promise another party, possible SLAs, published schema",
        "{n} data contract(s) with impossible terms",
    ),
    fail(
        "warehouse_contract_versions",
        "warehouse_version_publication",
        "SELECT COUNT(*) AS n FROM warehouse_contract_versions v"
        " WHERE v.major < 1 OR v.minor < 0"
        " OR (v.status IN ('published', 'superseded') AND ("
        "     v.published_by = '' OR v.published_on = ''"
        "     OR LOWER(v.published_by) = LOWER(v.created_by)"
        "     OR LENGTH(v.fingerprint) <> 64"
        "     OR v.compatibility NOT IN ('initial', 'compatible', 'breaking')"
        "     OR v.breaking_count <> (SELECT COUNT(*) FROM"
        "         warehouse_compatibility_changes c"
        "         WHERE c.version_id = v.id AND c.breaking = 1)"
        "     OR v.nonbreaking_count <> (SELECT COUNT(*) FROM"
        "         warehouse_compatibility_changes c"
        "         WHERE c.version_id = v.id AND c.breaking = 0)"
        "     OR (v.compatibility = 'breaking') <> (v.breaking_count > 0)))",
        "published versions are second-person and counts reconcile",
        "{n} contract version(s) whose publication does not reconcile",
    ),
    fail(
        "warehouse_contract_columns",
        "warehouse_contract_column_terms",
        "SELECT COUNT(*) AS n FROM warehouse_contract_columns"
        " WHERE position <= 0 OR nullable NOT IN (0, 1) OR is_key NOT IN (0, 1)"
        " OR (is_key = 1 AND nullable = 1)"
        " OR column_type NOT IN ('integer', 'cents', 'bps', 'text', 'date', 'boolean')",
        "contract columns carry possible types and non-null keys",
        "{n} contract column(s) with impossible terms",
    ),
    fail(
        "warehouse_contract_checks",
        "warehouse_check_verdict",
        "SELECT COUNT(*) AS n FROM warehouse_contract_checks"
        " WHERE rows_expected <= 0 OR rows_received < 0"
        " OR completeness_bps < 0 OR completeness_bps > 10000"
        " OR freshness_hours < 0 OR last_delivery_at > checked_at"
        " OR (verdict = 'pass') <> (breach_count = 0)",
        "SLA checks carry possible observations and verdicts",
        "{n} SLA check(s) with impossible observations or verdict",
    ),
    fail(
        "warehouse_breaches",
        "warehouse_breach_lifecycle",
        "SELECT COUNT(*) AS n FROM warehouse_breaches"
        " WHERE kind NOT IN ('freshness', 'completeness', 'compatibility')"
        " OR (kind = 'freshness' AND observed_value <= threshold_value)"
        " OR (kind = 'completeness' AND observed_value >= threshold_value)"
        " OR (status = 'resolved' AND (resolved_by = '' OR resolved_on = ''"
        "     OR resolved_on < detected_on"
        "     OR LOWER(resolved_by) = LOWER(created_by)))",
        "breaches breach their threshold and resolve second-person",
        "{n} breach(es) with impossible lifecycle",
    ),
    warn(
        "warehouse_jobs",
        "warehouse_jobs_draft",
        "SELECT COUNT(*) AS n FROM warehouse_jobs WHERE status = 'draft'",
        "no export jobs left in draft",
        "{n} export job(s) left in draft",
    ),
    warn(
        "warehouse_targets",
        "warehouse_targets_paused",
        "SELECT COUNT(*) AS n FROM warehouse_targets WHERE status = 'paused'",
        "no export targets paused",
        "{n} export target(s) paused",
    ),
    warn(
        "warehouse_metrics",
        "warehouse_metrics_draft",
        "SELECT COUNT(*) AS n FROM warehouse_metrics WHERE status = 'draft'",
        "no metrics left uncertified in draft",
        "{n} metric(s) left in draft",
    ),
    warn(
        "warehouse_contract_versions",
        "warehouse_versions_draft",
        "SELECT COUNT(*) AS n FROM warehouse_contract_versions WHERE status = 'draft'",
        "no contract schema versions left in draft",
        "{n} contract version(s) left in draft",
    ),
    warn(
        "warehouse_breaches",
        "warehouse_breaches_open",
        "SELECT COUNT(*) AS n FROM warehouse_breaches WHERE status IN ('open', 'acknowledged')",
        "no contract breaches open",
        "{n} contract breach(es) open",
    ),
)


def warehouse_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
