"""Benchmark definitions, runs, budgets and regression comparison."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import benchmarks, load_fixtures
from linenloop.db import Database
from linenloop.errors import NotFoundError, ValidationError


def test_list_benchmarks_defaults(db: Database) -> None:
    listed = {entry["name"]: entry for entry in benchmarks.list_benchmarks(db)}
    assert "customer_lookup" in listed
    assert "contract_list" in listed
    assert listed["customer_lookup"]["budget_source"] == "default"
    assert listed["customer_lookup"]["budget_ms_milli"] == 5000
    assert benchmarks.budget_for(db, "customer_lookup") == 5000
    with pytest.raises(NotFoundError):
        benchmarks.budget_for(db, "nope")


def test_run_benchmark_persists_stats(db: Database) -> None:
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1)
    run = benchmarks.run_benchmark(db, ACTOR, "B-1", "contract_list", iterations=10)
    assert run["status"] == "pass"
    assert run["iterations"] == 10
    assert run["rows_in_db"] >= 430
    assert run["checksum"] == 40  # 20 contracts x 2 lines
    assert run["min_ms_milli"] <= run["median_ms_milli"] <= run["max_ms_milli"]
    assert run["min_ms_milli"] <= run["p95_ms_milli"] <= run["max_ms_milli"]
    assert benchmarks.get_run(db, "B-1")["name"] == "contract_list"
    assert [row["code"] for row in benchmarks.history(db, "contract_list")] == ["B-1"]
    with pytest.raises(ValidationError):
        benchmarks.run_benchmark(db, ACTOR, "B-2", "nope")
    with pytest.raises(ValidationError):
        benchmarks.run_benchmark(db, ACTOR, "B-2", "contract_list", iterations=0)


def test_budget_override_and_failure(db: Database) -> None:
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1)
    set_row = benchmarks.set_budget(db, ACTOR, "delivery_board", 1)
    assert set_row["budget_source"] == "operator"
    assert benchmarks.budget_for(db, "delivery_board") == 1
    listed = {entry["name"]: entry for entry in benchmarks.list_benchmarks(db)}
    assert listed["delivery_board"]["budget_source"] == "operator"
    # A 1 milli-ms (1 microsecond) budget cannot be met by a grouped
    # join; the run records the failure instead of hiding it. Median
    # of several iterations keeps this from being a timing coin flip:
    # the query touches 80 delivery lines and cannot run in 1us.
    run = benchmarks.run_benchmark(db, ACTOR, "B-TIGHT", "delivery_board", iterations=10)
    assert run["budget_ms_milli"] == 1
    assert run["status"] == "fail"
    assert run["median_ms_milli"] > 1


def test_compare_regression(db: Database) -> None:
    assert benchmarks.compare(db, "contract_list")["runs"] == 0
    # Seed run history directly: comparing real timings would make the
    # regression assertion a coin flip, and the domain refuses to
    # fabricate a slow run on demand.
    with db.write():
        for code, median in (("B-OLD", 10000), ("B-NEW", 13000)):
            db.execute(
                "INSERT INTO benchmark_runs (code, name, ran_at, actor, rows_in_db,"
                " iterations, median_ms_milli, p95_ms_milli, budget_ms_milli, status)"
                " VALUES (?, 'contract_list', ?, ?, 100, 10, ?, ?, 50000, 'pass')",
                (
                    code,
                    f"2027-01-0{1 if code == 'B-OLD' else 2}T00:00:00+00:00",
                    ACTOR,
                    median,
                    median,
                ),
            )
    result = benchmarks.compare(db, "contract_list")
    assert result["latest_code"] == "B-NEW"
    assert result["previous_code"] == "B-OLD"
    assert result["delta_bps"] == 3000
    assert result["regression"] is True
    assert [row["name"] for row in benchmarks.compare_all(db)] == ["contract_list"]


def test_compare_no_regression_within_threshold(db: Database) -> None:
    with db.write():
        for code, median, day in (("B-1", 10000, 1), ("B-2", 11000, 2)):
            db.execute(
                "INSERT INTO benchmark_runs (code, name, ran_at, actor, rows_in_db,"
                " iterations, median_ms_milli, p95_ms_milli, budget_ms_milli, status)"
                " VALUES (?, 'invoice_totals', ?, ?, 100, 10, ?, ?, 20000, 'pass')",
                (code, f"2027-01-0{day}T00:00:00+00:00", ACTOR, median, median),
            )
    result = benchmarks.compare(db, "invoice_totals")
    assert result["delta_bps"] == 1000
    assert result["regression"] is False


def test_seed_benchmark_data(db: Database) -> None:
    report = benchmarks.seed_benchmark_data(db, ACTOR, "SEED-1", scale_factor=2, seed=4)
    assert report["scale_factor"] == 2
    assert report["counts"]["customers"] == 40
    assert report["counts"]["pieces"] == 200
    run = benchmarks.run_benchmark(db, ACTOR, "B-1", "piece_status", iterations=5)
    assert run["status"] == "pass"
    assert run["checksum"] > 0
    with pytest.raises(ValidationError):
        benchmarks.seed_benchmark_data(db, ACTOR, "SEED-2", scale_factor=99)


def test_run_all_suite(db: Database) -> None:
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1)
    suite = benchmarks.run_all(db, ACTOR, "SUITE-1", iterations=3)
    assert suite["ok"] is True
    assert suite["failed"] == []
    assert suite["passed"] == len(benchmarks.DEFINITIONS)
    assert len(benchmarks.history(db)) == len(benchmarks.DEFINITIONS)


def test_index_and_schema_benchmarks_registered(db: Database) -> None:
    listed = {row["name"]: row for row in benchmarks.list_benchmarks(db)}
    assert listed["invoice_lines"]["budget_ms_milli"] == 5000
    assert listed["schema_current"]["budget_ms_milli"] == 2000
    run = benchmarks.run_benchmark(db, ACTOR, "B-SCHEMA", "schema_current", iterations=5)
    assert run["checksum"] > 0
