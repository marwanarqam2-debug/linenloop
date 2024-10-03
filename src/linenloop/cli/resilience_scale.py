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


_bench_list = c.call_handler(benchmarks.list_benchmarks)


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


_bench_history = c.call_handler(benchmarks.history, "name", "limit")


_bench_budget = c.call_handler(benchmarks.set_budget, "name", "budget_ms_milli", actor=True)


_bench_run_all = c.call_handler(
    benchmarks.run_all, "code_prefix", "iterations", actor=True, negative_unless_key="ok"
)


def _register_bench(groups: SubParsers) -> None:
    g = c.add_group(groups, "bench", "performance benchmarks, budgets and regressions")
    c.register_table(
        g,
        {
            "list": ("list benchmark definitions and budgets", _bench_list, c.spec()),
            "run": (
                "run a benchmark (exit 1 over budget); --seed-scale seeds data first",
                _bench_run,
                c.spec("code! name! iterations:int=20 seed-scale:int=0 seed:int=1", "force:flag"),
            ),
            "run-all": (
                "run every benchmark (exit 1 when any is over budget)",
                _bench_run_all,
                c.spec("code-prefix! iterations:int=20"),
            ),
            "compare": (
                "latest run versus previous (exit 1 on >20% regression)",
                _bench_compare,
                c.spec("name"),
            ),
            "history": ("benchmark run history", _bench_history, c.spec("name @limit")),
            "budget": (
                "set an operator budget in milli-ms",
                _bench_budget,
                c.spec("name! budget-ms-milli:int!"),
            ),
        },
    )


_loadfix_generate = c.call_handler(
    load_fixtures.generate, "code", "scale", "seed", actor=True, kw={"force": "force"}
)


def _loadfix_presets(db: Database, a: Args) -> Result:
    return load_fixtures.presets(), 0


_loadfix_runs = c.call_handler(load_fixtures.list_runs, "limit")


_loadfix_verify = c.call_handler(load_fixtures.verify_fixtures, "seed", negative_unless_key="ok")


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
            "presets": ("list fixture scale presets", _loadfix_presets, c.spec()),
            "runs": ("list fixture generation runs", _loadfix_runs, c.spec("@limit")),
            "verify": (
                "verify one seed's fixture integrity (exit 1 on failure)",
                _loadfix_verify,
                c.spec("seed:int=1"),
            ),
        },
    )


_scale_snapshot = c.call_handler(scale_reports.take_snapshot, "code", actor=True)


_scale_growth = c.call_handler(scale_reports.growth, "code")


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


_scale_summary = c.call_handler(scale_reports.scale_summary)


_scale_largest = c.call_handler(scale_reports.largest_tables, "limit")


_scale_coverage = c.call_handler(scale_reports.index_coverage, negative_key="gap_count")


def _register_scale(groups: SubParsers) -> None:
    g = c.add_group(groups, "scale", "scale snapshots, growth, query plans, checks")
    c.register_table(
        g,
        {
            "snapshot": ("pin row counts and database bytes", _scale_snapshot, c.spec("code!")),
            "growth": ("growth since the previous snapshot", _scale_growth, c.spec("code")),
            "explain": (
                "query plan for one SELECT (exit 1 on scan warnings)",
                _scale_explain,
                c.spec("sql! params"),
            ),
            "checks": (
                "resilience doctor checks (exit 1 on failure)",
                _scale_checks,
                c.spec("backup-max-age-days:int=2 drill-max-age-days:int=30"),
            ),
            "summary": ("one-screen scale summary", _scale_summary, c.spec()),
            "largest": ("largest tables by row count", _scale_largest, c.spec("limit:int=20")),
            "coverage": (
                "FK index coverage (exit 1 when gaps exist)",
                _scale_coverage,
                c.spec(),
            ),
        },
    )


def register(groups: SubParsers) -> None:
    _register_bench(groups)
    _register_loadfix(groups)
    _register_scale(groups)
