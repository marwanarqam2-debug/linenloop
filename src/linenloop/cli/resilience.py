"""Resilience command groups: backup, pitr, dbmaint, bench, loadfix, scale."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from linenloop import (
    backup_drills,
    backup_retention,
    benchmarks,
    db_maintenance,
    load_fixtures,
    pitr,
    resilience_checks,
    scale_reports,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft, flag = c.required, c.integer, c.defaulted, c.flag
LIMIT = c.LIMIT_ARG


# --- backup ---------------------------------------------------------------


def _backup_register(db: Database, a: Args) -> Result:
    return backup_drills.register_backup(
        db, c.actor_from(a), a.code, a.kind, a.path, a.created_at
    ), 0


def _backup_list(db: Database, a: Args) -> Result:
    return backup_drills.list_backups(db, a.kind, a.status, a.limit), 0


def _backup_verify(db: Database, a: Args) -> Result:
    result = backup_drills.verify_backup(db, c.actor_from(a), a.code)
    return result, 0 if result["ok"] else 1


def _backup_drill(db: Database, a: Args) -> Result:
    result = backup_drills.run_drill(db, c.actor_from(a), a.code, a.backup, a.work_dir)
    return result, 0 if result["result"] == "pass" else 1


def _backup_drills(db: Database, a: Args) -> Result:
    rows = backup_drills.list_drills(db, a.backup, a.limit)
    status = backup_drills.drill_status(db, a.max_age_days)
    return {"drills": rows, "status": status}, 1 if status["overdue"] else 0


def _backup_retention(db: Database, a: Args) -> Result:
    plan = backup_retention.retention_plan(db, a.keep_daily, a.keep_weekly)
    if not a.apply:
        return plan, 1 if plan["candidates"] else 0
    codes = [str(row["code"]) for row in plan["candidates"]]
    if not codes:
        return {"pruned": [], "freed_bytes": 0}, 0
    return backup_retention.apply_retention(db, c.actor_from(a), codes, confirm=True), 0


def _backup_verify_all(db: Database, a: Args) -> Result:
    result = backup_retention.verify_all(db, c.actor_from(a), a.kind)
    return result, 0 if result["ok"] else 1


def _register_backup(groups: SubParsers) -> None:
    g = c.add_group(groups, "backup", "backup registry, verification, drills, retention")
    c.register_table(
        g,
        {
            "register": (
                "register a backup/export file with its fingerprint",
                _backup_register,
                (req("--code"), dft("--kind", "backup"), req("--path"), "--created-at"),
            ),
            "verify": (
                "verify a registered backup (exit 1 on mismatch)",
                _backup_verify,
                ("code",),
            ),
            "verify-all": (
                "verify every live backup (exit 1 when any fails)",
                _backup_verify_all,
                ("--kind",),
            ),
            "drill": (
                "restore a backup into a throwaway target (exit 1 on failure)",
                _backup_drill,
                (req("--code"), req("--backup"), "--work-dir"),
            ),
            "drills": (
                "list drills and drill recency (exit 1 when overdue)",
                _backup_drills,
                ("--backup", int_arg("--max-age-days", 30), LIMIT),
            ),
            "retention": (
                "retention plan; --apply prunes candidates (exit 1 when candidates exist)",
                _backup_retention,
                (int_arg("--keep-daily", 7), int_arg("--keep-weekly", 4), flag("--apply")),
            ),
        },
    )
    c.list_leaf(g, "list registered backups", _backup_list, "--kind", "--status")


# --- pitr -----------------------------------------------------------------


def _pitr_manifest(db: Database, a: Args) -> Result:
    snapshot = pitr.read_snapshot_file(a.file)
    manifest = pitr.snapshot_manifest(snapshot, a.exported_at)
    if a.write:
        return pitr.write_manifest(snapshot, a.write, a.exported_at), 0
    if a.verify_against:
        recorded = _read_json_object(a.verify_against, "manifest")
        result = pitr.verify_manifest(snapshot, recorded)
        return result, 0 if result["ok"] else 1
    return manifest, 0


def _read_json_object(path: str, field: str) -> dict[str, object]:
    try:
        parsed = json.loads(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValidationError(f"cannot read {field} {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"{field} {path} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError(f"{field} file must contain a JSON object")
    return parsed


def _pitr_plan(db: Database, a: Args) -> Result:
    snapshot = pitr.read_snapshot_file(a.file)
    plan = pitr.build_restore_plan(db, snapshot, a.as_of, a.snapshot_at, a.limit)
    return plan, 1 if plan["manual"] else 0


def _pitr_restore(db: Database, a: Args) -> Result:
    snapshot = pitr.read_snapshot_file(a.file)
    return pitr.restore_to(a.target, snapshot, c.actor_from(a), overwrite=a.overwrite), 0


def _register_pitr(groups: SubParsers) -> None:
    g = c.add_group(groups, "pitr", "point-in-time restore planning and snapshot restore")
    c.register_table(
        g,
        {
            "manifest": (
                "snapshot manifest; --verify-against checks one (exit 1 on mismatch)",
                _pitr_manifest,
                (req("--file"), "--exported-at", "--verify-against", "--write"),
            ),
            "plan": (
                "audit replay plan to a moment (exit 1 when manual entries exist)",
                _pitr_plan,
                (req("--file"), req("--as-of"), "--snapshot-at", int_arg("--limit", 1000)),
            ),
            "restore": (
                "restore a snapshot into a fresh database file",
                _pitr_restore,
                (req("--file"), req("--target"), flag("--overwrite")),
            ),
        },
    )


# --- dbmaint --------------------------------------------------------------


def _maint_analyse(db: Database, a: Args) -> Result:
    return db_maintenance.analyse(db, c.actor_from(a), a.code), 0


def _maint_vacuum(db: Database, a: Args) -> Result:
    if a.into:
        return db_maintenance.vacuum_into(db, c.actor_from(a), a.code, a.into), 0
    return db_maintenance.vacuum(db, c.actor_from(a), a.code), 0


def _maint_integrity(db: Database, a: Args) -> Result:
    if a.code:
        result = db_maintenance.integrity(db, c.actor_from(a), a.code)
        return result, 0 if result["ok"] else 1
    report = db_maintenance.integrity_report(db)
    return report, 0 if report["ok"] else 1


def _maint_sizes(db: Database, a: Args) -> Result:
    return {
        "summary": db_maintenance.maintenance_summary(db),
        "tables": db_maintenance.table_sizes(db)[: a.limit],
    }, 0


def _maint_indexes(db: Database, a: Args) -> Result:
    redundant = db_maintenance.redundant_indexes(db)
    return {"indexes": db_maintenance.index_inventory(db), "redundant": redundant}, (
        1 if redundant else 0
    )


def _maint_recommend(db: Database, a: Args) -> Result:
    advice = db_maintenance.recommendations(db)
    return advice, 1 if any(entry["severity"] == "warn" for entry in advice) else 0


def _maint_history(db: Database, a: Args) -> Result:
    return db_maintenance.list_runs(db, a.op, a.limit), 0


def _register_dbmaint(groups: SubParsers) -> None:
    g = c.add_group(groups, "dbmaint", "database maintenance: analyse, vacuum, integrity")
    c.register_table(
        g,
        {
            "analyse": ("refresh query-planner statistics", _maint_analyse, (req("--code"),)),
            "vacuum": (
                "vacuum, or vacuum into a fresh copy with --into",
                _maint_vacuum,
                (req("--code"), "--into"),
            ),
            "integrity": (
                "deep integrity check, recorded with --code (exit 1 on failure)",
                _maint_integrity,
                ("--code",),
            ),
            "sizes": (
                "database and per-table sizes",
                _maint_sizes,
                (int_arg("--limit", 20),),
            ),
            "indexes": (
                "index inventory and redundancy (exit 1 when redundant indexes exist)",
                _maint_indexes,
                (),
            ),
            "history": ("maintenance run history", _maint_history, ("--op", LIMIT)),
            "recommend": (
                "maintenance recommendations (exit 1 on warnings)",
                _maint_recommend,
                (),
            ),
        },
    )


# --- bench ----------------------------------------------------------------


def _bench_list(db: Database, a: Args) -> Result:
    return benchmarks.list_benchmarks(db), 0


def _bench_run(db: Database, a: Args) -> Result:
    if a.seed_scale:
        seeded = benchmarks.seed_benchmark_data(
            db, c.actor_from(a), f"{a.code}-seed", a.seed_scale, a.seed, force=a.force
        )
        result = benchmarks.run_benchmark(db, c.actor_from(a), a.code, a.name, a.iterations)
        return {"seeded": seeded, "run": result}, 0 if result["status"] == "pass" else 1
    result = benchmarks.run_benchmark(db, c.actor_from(a), a.code, a.name, a.iterations)
    return result, 0 if result["status"] == "pass" else 1


def _bench_compare(db: Database, a: Args) -> Result:
    if a.name:
        result = benchmarks.compare(db, a.name)
        return result, 1 if result["regression"] else 0
    rows = benchmarks.compare_all(db)
    return rows, 1 if any(row["regression"] for row in rows) else 0


def _bench_history(db: Database, a: Args) -> Result:
    return benchmarks.history(db, a.name, a.limit), 0


def _bench_budget(db: Database, a: Args) -> Result:
    return benchmarks.set_budget(db, c.actor_from(a), a.name, a.budget_ms_milli), 0


def _bench_run_all(db: Database, a: Args) -> Result:
    result = benchmarks.run_all(db, c.actor_from(a), a.code_prefix, a.iterations)
    return result, 0 if result["ok"] else 1


def _register_bench(groups: SubParsers) -> None:
    g = c.add_group(groups, "bench", "performance benchmarks, budgets and regressions")
    c.register_table(
        g,
        {
            "list": ("list benchmark definitions and budgets", _bench_list, ()),
            "run": (
                "run a benchmark (exit 1 over budget); --seed-scale seeds data first",
                _bench_run,
                (
                    req("--code"),
                    req("--name"),
                    int_arg("--iterations", 20),
                    int_arg("--seed-scale", 0),
                    int_arg("--seed", 1),
                    flag("--force"),
                ),
            ),
            "run-all": (
                "run every benchmark (exit 1 when any is over budget)",
                _bench_run_all,
                (req("--code-prefix"), int_arg("--iterations", 20)),
            ),
            "compare": (
                "latest run versus previous (exit 1 on >20% regression)",
                _bench_compare,
                ("--name",),
            ),
            "history": ("benchmark run history", _bench_history, ("--name", LIMIT)),
            "budget": (
                "set an operator budget in milli-ms",
                _bench_budget,
                (req("--name"), int_arg("--budget-ms-milli")),
            ),
        },
    )


# --- loadfix --------------------------------------------------------------


def _loadfix_generate(db: Database, a: Args) -> Result:
    return load_fixtures.generate(db, c.actor_from(a), a.code, a.scale, a.seed, force=a.force), 0


def _loadfix_presets(db: Database, a: Args) -> Result:
    return load_fixtures.presets(), 0


def _loadfix_runs(db: Database, a: Args) -> Result:
    return load_fixtures.list_runs(db, a.limit), 0


def _loadfix_verify(db: Database, a: Args) -> Result:
    result = load_fixtures.verify_fixtures(db, a.seed)
    return result, 0 if result["ok"] else 1


def _register_loadfix(groups: SubParsers) -> None:
    g = c.add_group(groups, "loadfix", "deterministic bulk fixture generation")
    c.register_table(
        g,
        {
            "generate": (
                "generate fixture data at a preset scale",
                _loadfix_generate,
                (
                    req("--code"),
                    dft("--scale", "small"),
                    int_arg("--seed", 1),
                    flag("--force"),
                ),
            ),
            "presets": ("list fixture scale presets", _loadfix_presets, ()),
            "runs": ("list fixture generation runs", _loadfix_runs, (LIMIT,)),
            "verify": (
                "verify one seed's fixture integrity (exit 1 on failure)",
                _loadfix_verify,
                (int_arg("--seed", 1),),
            ),
        },
    )


# --- scale ----------------------------------------------------------------


def _scale_snapshot(db: Database, a: Args) -> Result:
    return scale_reports.take_snapshot(db, c.actor_from(a), a.code), 0


def _scale_growth(db: Database, a: Args) -> Result:
    return scale_reports.growth(db, a.code), 0


def _scale_explain(db: Database, a: Args) -> Result:
    params: tuple[object, ...] = ()
    if a.params:
        try:
            parsed = json.loads(a.params)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"--params must be a JSON array: {exc}") from exc
        if not isinstance(parsed, list):
            raise ValidationError("--params must be a JSON array")
        params = tuple(parsed)
    result = scale_reports.explain(db, a.sql, params)
    return result, 0 if result["ok"] else 1


def _scale_checks(db: Database, a: Args) -> Result:
    summary = resilience_checks.checks_summary(
        resilience_checks.resilience_checks(db, a.backup_max_age_days, a.drill_max_age_days)
    )
    return summary, 1 if summary["status"] == "fail" else 0


def _scale_summary(db: Database, a: Args) -> Result:
    return scale_reports.scale_summary(db), 0


def _scale_largest(db: Database, a: Args) -> Result:
    return scale_reports.largest_tables(db, a.limit), 0


def _scale_coverage(db: Database, a: Args) -> Result:
    result = scale_reports.index_coverage(db)
    return result, 1 if result["gap_count"] else 0


def _register_scale(groups: SubParsers) -> None:
    g = c.add_group(groups, "scale", "scale snapshots, growth, query plans, checks")
    c.register_table(
        g,
        {
            "snapshot": ("pin row counts and database bytes", _scale_snapshot, (req("--code"),)),
            "growth": ("growth since the previous snapshot", _scale_growth, ("--code",)),
            "explain": (
                "query plan for one SELECT (exit 1 on scan warnings)",
                _scale_explain,
                (req("--sql"), "--params"),
            ),
            "checks": (
                "resilience doctor checks (exit 1 on failure)",
                _scale_checks,
                (int_arg("--backup-max-age-days", 2), int_arg("--drill-max-age-days", 30)),
            ),
            "summary": ("one-screen scale summary", _scale_summary, ()),
            "largest": ("largest tables by row count", _scale_largest, (int_arg("--limit", 20),)),
            "coverage": (
                "FK index coverage (exit 1 when gaps exist)",
                _scale_coverage,
                (),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_backup(groups)
    _register_pitr(groups)
    _register_dbmaint(groups)
    _register_bench(groups)
    _register_loadfix(groups)
    _register_scale(groups)
