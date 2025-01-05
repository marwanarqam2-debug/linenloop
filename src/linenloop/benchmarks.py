"""Performance benchmarks with budgets and regression comparison.

Benchmark definitions are data -- name, description, default budget
-- plus a registry of query callables in code, because a benchmark
stored as SQL text in the database would be an injection surface
dressed as configuration. Each callable returns a checksum of what
it read so the work cannot be optimised away and a benchmark that
suddenly reads nothing is visible in its own output.

Timings are integer milli-milliseconds (microsecond precision without
floats in stored records). A run is judged against its budget --
operator-set in ``benchmark_budgets``, else the definition default --
and ``compare`` flags a median more than 20% slower than the
previous run of the same benchmark, which is the regression signal
that matters; single-run noise is why the median, not the mean or
the minimum, is the judged number.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import Any

from linenloop import load_fixtures
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded
from linenloop.resilience_common import table_counts

REGRESSION_BPS = 2000  # 20% slower median than the previous run


def _customer_lookup(db: Database) -> int:
    row = db.query_one("SELECT code FROM customers ORDER BY code LIMIT 1")
    if row is None:
        return 0
    found = db.query_one(
        "SELECT id, credit_limit_cents FROM customers WHERE code = ?", (row["code"],)
    )
    return int(found["credit_limit_cents"]) if found else 0


def _contract_list(db: Database) -> int:
    rows = db.query(
        "SELECT c.code, cu.code AS customer, COUNT(cl.item_id) AS lines"
        " FROM contracts c JOIN customers cu ON cu.id = c.customer_id"
        " LEFT JOIN contract_lines cl ON cl.contract_id = c.id"
        " WHERE c.status = 'active' GROUP BY c.id ORDER BY c.code LIMIT 500"
    )
    return sum(int(row["lines"]) for row in rows)


def _delivery_board(db: Database) -> int:
    rows = db.query(
        "SELECT d.scheduled_on, d.status, COUNT(*) AS n,"
        " COALESCE(SUM(dl.quantity_planned), 0) AS pieces"
        " FROM deliveries d LEFT JOIN delivery_lines dl ON dl.delivery_id = d.id"
        " GROUP BY d.scheduled_on, d.status ORDER BY d.scheduled_on LIMIT 500"
    )
    return sum(int(row["pieces"]) for row in rows)


def _invoice_totals(db: Database) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(total_cents), 0) AS total, COUNT(*) AS n FROM invoices"
        " WHERE status = 'issued'"
    )
    return int(row["total"]) if row else 0


def _stock_by_item(db: Database) -> int:
    rows = db.query(
        "SELECT i.code, COALESCE(SUM(s.quantity), 0) AS quantity FROM items i"
        " LEFT JOIN stock_balances s ON s.item_id = i.id GROUP BY i.id ORDER BY i.code"
    )
    return sum(int(row["quantity"]) for row in rows)


def _audit_recent(db: Database) -> int:
    rows = db.query(
        "SELECT action, COUNT(*) AS n FROM audit_log GROUP BY action ORDER BY n DESC LIMIT 50"
    )
    return sum(int(row["n"]) for row in rows)


def _piece_status(db: Database) -> int:
    rows = db.query(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(wash_count), 0) AS washes"
        " FROM pieces GROUP BY status"
    )
    return sum(int(row["washes"]) for row in rows)


def _customer_search(db: Database) -> int:
    rows = db.query(
        "SELECT code, name FROM customers WHERE name LIKE ? ORDER BY code LIMIT 100",
        ("%customer 1%",),
    )
    return len(rows)


def _invoice_lines(db: Database) -> int:
    row = db.query_one("SELECT id FROM invoices ORDER BY id LIMIT 1")
    if row is None:
        return 0
    lines = db.query(
        "SELECT quantity, unit_cents FROM invoice_lines WHERE invoice_id = ?",
        (row["id"],),
    )
    return sum(int(line["quantity"]) * int(line["unit_cents"]) for line in lines)


def _schema_current(db: Database) -> int:
    return db.migrate()


# name -> (description, default budget milli-ms, callable)
DEFINITIONS: dict[str, tuple[str, int, Callable[[Database], int]]] = {
    "customer_lookup": ("fetch one customer by code", 5000, _customer_lookup),
    "contract_list": ("active contracts with line counts", 50000, _contract_list),
    "delivery_board": ("deliveries grouped by day and status", 50000, _delivery_board),
    "invoice_totals": ("sum of issued invoice totals", 20000, _invoice_totals),
    "stock_by_item": ("stock quantity per item", 20000, _stock_by_item),
    "audit_recent": ("audit entries grouped by action", 50000, _audit_recent),
    "piece_status": ("pieces grouped by status with wash counts", 50000, _piece_status),
    "customer_search": ("substring search over customer names", 50000, _customer_search),
    "invoice_lines": ("lines of one invoice via foreign-key index", 5000, _invoice_lines),
    "schema_current": ("migrate() no-op on a current database", 2000, _schema_current),
}


def list_benchmarks(db: Database) -> list[dict[str, Any]]:
    """Definitions with their effective budgets."""
    overrides = {
        str(row["name"]): int(row["budget_ms_milli"])
        for row in db.query("SELECT name, budget_ms_milli FROM benchmark_budgets")
    }
    return [
        {
            "name": name,
            "description": description,
            "budget_ms_milli": overrides.get(name, default),
            "budget_source": "operator" if name in overrides else "default",
        }
        for name, (description, default, _fn) in sorted(DEFINITIONS.items())
    ]


def budget_for(db: Database, name: str) -> int:
    if name not in DEFINITIONS:
        raise NotFoundError(f"no such benchmark: {name}")
    row = db.query_one("SELECT budget_ms_milli FROM benchmark_budgets WHERE name = ?", (name,))
    return int(row["budget_ms_milli"]) if row else DEFINITIONS[name][1]


@mutation
def set_budget(db: Database, actor: str, name: str, budget_ms_milli: int) -> Row:
    """Operator budget override for one benchmark, in milli-ms."""
    name = v.require_choice(name, tuple(DEFINITIONS), "benchmark")
    v.require_int(budget_ms_milli, "budget milli-ms", 1, 3600000)
    db.execute(
        "INSERT INTO benchmark_budgets (name, budget_ms_milli, actor, updated_at)"
        " VALUES (?, ?, ?, ?)"
        " ON CONFLICT(name) DO UPDATE SET budget_ms_milli = excluded.budget_ms_milli,"
        " actor = excluded.actor, updated_at = excluded.updated_at",
        (name, budget_ms_milli, actor, utc_now()),
    )
    db.audit(
        actor, "bench.budget", "benchmark", None, {"name": name, "budget_ms_milli": budget_ms_milli}
    )
    return {"name": name, "budget_ms_milli": budget_ms_milli, "budget_source": "operator"}


def _stats(samples_ms_milli: list[int]) -> dict[str, int]:
    ordered = sorted(samples_ms_milli)
    count = len(ordered)
    median = (
        ordered[count // 2] if count % 2 else (ordered[count // 2 - 1] + ordered[count // 2]) // 2
    )
    p95_index = min(count - 1, math.ceil(count * 95 / 100) - 1)
    return {
        "min_ms_milli": ordered[0],
        "median_ms_milli": median,
        "p95_ms_milli": ordered[p95_index],
        "max_ms_milli": ordered[-1],
    }


@mutation
def run_benchmark(db: Database, actor: str, code: str, name: str, iterations: int = 20) -> Row:
    """Time one benchmark and persist the run against its budget.

    One warm-up call runs untimed so page-cache cold misses land
    there, not in the samples; the judged status is median versus
    budget, with p95 recorded for the tail.
    """
    code = v.require_code(code)
    name = v.require_choice(name, tuple(DEFINITIONS), "benchmark")
    v.require_int(iterations, "iterations", 1, 10000)
    ensure_new_code(db, "benchmark_runs", code, "benchmark run")
    fn = DEFINITIONS[name][2]
    checksum = fn(db)  # warm-up, also proves the query runs at all
    samples: list[int] = []
    for _ in range(iterations):
        started = time.perf_counter()
        checksum = fn(db)
        samples.append(int((time.perf_counter() - started) * 1000000))
    stats = _stats(samples)
    budget = budget_for(db, name)
    status = "pass" if stats["median_ms_milli"] <= budget else "fail"
    rows_in_db = sum(table_counts(db).values())
    insert_coded(
        db,
        actor,
        "benchmark_runs",
        "benchmark_run",
        {
            "code": code,
            "name": name,
            "ran_at": utc_now(),
            "actor": actor,
            "rows_in_db": rows_in_db,
            "iterations": iterations,
            "min_ms_milli": stats["min_ms_milli"],
            "median_ms_milli": stats["median_ms_milli"],
            "p95_ms_milli": stats["p95_ms_milli"],
            "max_ms_milli": stats["max_ms_milli"],
            "budget_ms_milli": budget,
            "status": status,
        },
        {
            "code": code,
            "name": name,
            "median_ms_milli": stats["median_ms_milli"],
            "status": status,
            "checksum": checksum,
        },
        action="bench.run",
    )
    return {**get_run(db, code), "checksum": checksum}


def get_run(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM benchmark_runs WHERE code = ?", code, "benchmark run")


def history(db: Database, name: str | None = None, limit: int = 500) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if name is not None:
        filters.append(("name", v.require_choice(name, tuple(DEFINITIONS), "benchmark")))
    return list_coded(db, "benchmark_runs", limit, *filters)


def compare(db: Database, name: str) -> dict[str, Any]:
    """Latest run versus its predecessor; flag >20% median regression."""
    name = v.require_choice(name, tuple(DEFINITIONS), "benchmark")
    rows = db.query(
        "SELECT * FROM benchmark_runs WHERE name = ? ORDER BY ran_at DESC, id DESC LIMIT 2",
        (name,),
    )
    if not rows:
        return {
            "name": name,
            "runs": 0,
            "regression": False,
            "detail": "no runs recorded for this benchmark",
        }
    latest = rows[0]
    result: dict[str, Any] = {
        "name": name,
        "runs": len(rows),
        "latest_code": latest["code"],
        "latest_median_ms_milli": latest["median_ms_milli"],
        "budget_ms_milli": latest["budget_ms_milli"],
        "status": latest["status"],
        "previous_code": "",
        "previous_median_ms_milli": None,
        "delta_bps": None,
        "regression": False,
    }
    if len(rows) == 2:
        previous = rows[1]
        before = int(previous["median_ms_milli"])
        after = int(latest["median_ms_milli"])
        # A zero-median predecessor (sub-microsecond query) cannot
        # yield a ratio; report the delta as absent, not infinite.
        delta_bps = (after - before) * 10000 // before if before > 0 else None
        result.update(
            previous_code=previous["code"],
            previous_median_ms_milli=before,
            delta_bps=delta_bps,
            regression=delta_bps is not None and delta_bps > REGRESSION_BPS,
        )
    return result


def compare_all(db: Database) -> list[dict[str, Any]]:
    """Regression comparison for every benchmark that has run."""
    names = [
        str(row["name"])
        for row in db.query("SELECT DISTINCT name FROM benchmark_runs ORDER BY name")
    ]
    return [compare(db, name) for name in names if name in DEFINITIONS]


@mutation
def seed_benchmark_data(
    db: Database,
    actor: str,
    code: str,
    scale_factor: int = 1,
    seed: int = 1,
    force: bool = False,
) -> dict[str, Any]:
    """Seed a benchmark-shaped database at ``scale_factor`` x base.

    Base shape is the load-fixture "small" preset; the factor is
    bounded so a typo cannot ask for a million rows on a laptop.
    """
    v.require_int(scale_factor, "scale factor", 1, 20)
    base = load_fixtures.PRESETS["small"]
    counts = {key: value * scale_factor for key, value in base.items()}
    report = load_fixtures.generate_counts(db, actor, code, counts, seed=seed, force=force)
    return {**report, "scale_factor": scale_factor}


def run_all(db: Database, actor: str, code_prefix: str, iterations: int = 20) -> dict[str, Any]:
    """Run every benchmark once, codes derived from ``code_prefix``.

    The suite view an operator wants after a release: each run is
    persisted individually (so history/compare keep working) and the
    summary names the failures instead of burying them in rows.
    """
    prefix = v.require_code(code_prefix, "code prefix")
    runs: list[Row] = []
    for name in sorted(DEFINITIONS):
        runs.append(run_benchmark(db, actor, f"{prefix}-{name}", name, iterations))
    failed = [str(run["name"]) for run in runs if run["status"] != "pass"]
    return {"runs": runs, "passed": len(runs) - len(failed), "failed": failed, "ok": not failed}
