"""Benchmark, load-fixture and scale command groups."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from linenloop import (
    benchmarks,
    load_fixtures,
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
    _register_bench(groups)
    _register_loadfix(groups)
    _register_scale(groups)
