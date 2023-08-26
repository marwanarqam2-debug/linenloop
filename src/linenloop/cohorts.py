"""Customer cohort analysis: retention and revenue by start period.

A cohort is the set of customers who started in the same month or
quarter -- by first contract (the default), first invoice, or record
creation. For each age in periods since start, a cell reports how
many were revenue-active (a non-void invoice issued in that period)
and what they were billed. Retention on issued invoices is a
billing-rhythm measure: quarterly billers look absent between
invoices, so match granularity to billing rhythm. Runs persist with
their parameters so a quoted matrix can be re-derived.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

GRANULARITIES = ("month", "quarter")
BASES = ("first_contract", "first_invoice", "customer_created")

_BASIS_SQL = {
    "first_contract": (
        "SELECT cu.id, cu.code, MIN(c.starts_on) AS started_on FROM customers cu"
        " JOIN contracts c ON c.customer_id = cu.id GROUP BY cu.id"
    ),
    "first_invoice": (
        "SELECT cu.id, cu.code, MIN(i.issued_on) AS started_on FROM customers cu"
        " JOIN invoices i ON i.customer_id = cu.id"
        " WHERE i.issued_on IS NOT NULL AND i.status != 'void' GROUP BY cu.id"
    ),
    "customer_created": (
        "SELECT cu.id, cu.code, substr(cu.created_at, 1, 10) AS started_on FROM customers cu"
    ),
}


def period_index(day: date, granularity: str) -> int:
    """Monotonic period number: months or quarters since year zero."""
    if granularity == "month":
        return day.year * 12 + (day.month - 1)
    if granularity == "quarter":
        return day.year * 4 + (day.month - 1) // 3
    raise ValidationError(f"granularity must be one of {', '.join(GRANULARITIES)}: {granularity}")


def period_label(index: int, granularity: str) -> str:
    if granularity == "month":
        return f"{index // 12:04d}-{index % 12 + 1:02d}"
    if granularity == "quarter":
        return f"{index // 4:04d}-Q{index % 4 + 1}"
    raise ValidationError(f"granularity must be one of {', '.join(GRANULARITIES)}: {granularity}")


def compute_cohorts(
    db: Database,
    granularity: str = "month",
    basis: str = "first_contract",
    as_of: str | None = None,
    max_age: int = 24,
) -> Row:
    """The retention/revenue matrix, computed in two queries total."""
    granularity = v.require_choice(granularity, GRANULARITIES, "granularity")
    basis = v.require_choice(basis, BASES, "basis")
    v.require_int(max_age, "max age", 0, 120)
    horizon = v.parse_date(as_of, "as-of date") if as_of else date.today()
    horizon_index = period_index(horizon, granularity)

    starts = db.query(_BASIS_SQL[basis])
    cohort_of: dict[int, int] = {}
    members: dict[int, list[int]] = {}
    for row in starts:
        started = date.fromisoformat(str(row["started_on"])[:10])
        index = period_index(started, granularity)
        if index > horizon_index:
            continue
        cohort_of[int(row["id"])] = index
        members.setdefault(index, []).append(int(row["id"]))
    if not members:
        raise ValidationError(
            f"no customers have a {basis.replace('_', ' ')} on or before {horizon.isoformat()}"
        )

    # Revenue per customer per period, one grouped query; bucketing by
    # cohort age happens here so month/quarter share one code path.
    revenue: dict[tuple[int, int], int] = {}
    active: dict[tuple[int, int], set[int]] = {}
    rows = db.query(
        "SELECT customer_id, substr(issued_on, 1, 7) AS month,"
        " SUM(total_cents) AS total FROM invoices"
        " WHERE issued_on IS NOT NULL AND status != 'void'"
        " AND issued_on <= ? GROUP BY customer_id, month",
        (horizon.isoformat(),),
    )
    for row in rows:
        customer_id = int(row["customer_id"])
        cohort = cohort_of.get(customer_id)
        if cohort is None:
            continue
        year, month = (int(part) for part in str(row["month"]).split("-"))
        age = period_index(date(year, month, 1), granularity) - cohort
        if age < 0 or age > max_age:
            continue
        key = (cohort, age)
        revenue[key] = revenue.get(key, 0) + int(row["total"])
        active.setdefault(key, set()).add(customer_id)

    cohorts: list[Row] = []
    age_totals: dict[int, list[int]] = {}
    for cohort in sorted(members):
        total = len(members[cohort])
        cells: list[Row] = []
        for age in range(0, min(max_age, horizon_index - cohort) + 1):
            key = (cohort, age)
            active_n = len(active.get(key, set()))
            cents = revenue.get(key, 0)
            cells.append(
                {
                    "age_periods": age,
                    "period": period_label(cohort + age, granularity),
                    "customers_total": total,
                    "customers_active": active_n,
                    "retention_percent": round(100 * active_n / total, 2),
                    "revenue_cents": cents,
                    "revenue_per_customer_cents": cents // total,
                    "revenue_per_active_cents": cents // active_n if active_n else 0,
                }
            )
            bucket = age_totals.setdefault(age, [0, 0, 0])
            bucket[0] += total
            bucket[1] += active_n
            bucket[2] += cents
        cohorts.append(
            {"cohort_period": period_label(cohort, granularity), "customers": total, "cells": cells}
        )
    curve = [
        {
            "age_periods": age,
            "customers_total": totals[0],
            "customers_active": totals[1],
            "retention_percent": round(100 * totals[1] / totals[0], 2),
            "revenue_cents": totals[2],
        }
        for age, totals in sorted(age_totals.items())
    ]
    return {
        "granularity": granularity,
        "basis": basis,
        "as_of": horizon.isoformat(),
        "max_age": max_age,
        "cohorts": cohorts,
        "retention_curve": curve,
        "summary": {
            "cohorts": len(cohorts),
            "customers": sum(len(ids) for ids in members.values()),
            "periods_observed": len(curve),
        },
    }


@mutation
def run_cohort(
    db: Database,
    actor: str,
    code: str,
    granularity: str = "month",
    basis: str = "first_contract",
    as_of: str | None = None,
    max_age: int = 24,
) -> Row:
    code = v.require_code(code, "cohort run code")
    ensure_new_code(db, "cohort_runs", code, "cohort run code")
    result = compute_cohorts(db, granularity, basis, as_of, max_age)
    cursor = db.execute(
        "INSERT INTO cohort_runs (code, granularity, basis, as_of, max_age, actor,"
        " params, summary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            result["granularity"],
            result["basis"],
            result["as_of"],
            result["max_age"],
            actor,
            json.dumps(
                {"granularity": granularity, "basis": basis, "max_age": max_age},
                sort_keys=True,
            ),
            json.dumps(result["summary"], sort_keys=True),
            utc_now(),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    for cohort in result["cohorts"]:
        for cell in cohort["cells"]:
            db.execute(
                "INSERT INTO cohort_cells (run_id, cohort_period, age_periods,"
                " customers_total, customers_active, retention_bps, revenue_cents,"
                " revenue_per_customer_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    cohort["cohort_period"],
                    cell["age_periods"],
                    cell["customers_total"],
                    cell["customers_active"],
                    round(cell["retention_percent"] * 100),
                    cell["revenue_cents"],
                    cell["revenue_per_customer_cents"],
                ),
            )
    db.audit(
        actor,
        "cohort.run",
        "cohort_run",
        run_id,
        {"code": code, "cohorts": result["summary"]["cohorts"]},
    )
    return {
        **get_cohort_run(db, code),
        "cohorts": result["cohorts"],
        "retention_curve": result["retention_curve"],
    }


def get_cohort_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db, "SELECT * FROM cohort_runs WHERE code = ?", code, "cohort run", "cohort run code"
    )
    row["params"] = json.loads(str(row["params"]))
    row["summary"] = json.loads(str(row["summary"]))
    return row


def list_cohort_runs(db: Database, limit: int = 500) -> list[Row]:
    rows = list_coded(db, "cohort_runs", limit)
    for row in rows:
        row["summary"] = json.loads(str(row["summary"]))
        row.pop("params", None)
    return rows


def cohort_matrix(db: Database, code: str) -> Row:
    """Persisted matrix for a run, pivoted one row per cohort."""
    run = get_cohort_run(db, code)
    cells = db.query(
        "SELECT * FROM cohort_cells WHERE run_id = ? ORDER BY cohort_period, age_periods",
        (run["id"],),
    )
    cohorts: dict[str, Row] = {}
    for cell in cells:
        entry = cohorts.setdefault(
            str(cell["cohort_period"]),
            {
                "cohort_period": cell["cohort_period"],
                "customers": cell["customers_total"],
                "cells": [],
            },
        )
        entry["cells"].append(
            {
                "age_periods": cell["age_periods"],
                "customers_active": cell["customers_active"],
                "retention_percent": round(int(cell["retention_bps"]) / 100, 2),
                "revenue_cents": cell["revenue_cents"],
                "revenue_per_customer_cents": cell["revenue_per_customer_cents"],
            }
        )
    return {"run": run, "cohorts": list(cohorts.values())}


def cohort_curve(db: Database, code: str, cohort_period: str) -> list[Row]:
    """One cohort's retention/revenue curve from a persisted run."""
    matrix = cohort_matrix(db, code)
    for cohort in matrix["cohorts"]:
        if cohort["cohort_period"] == cohort_period:
            return [
                {"cohort_period": cohort_period, "customers": cohort["customers"], **cell}
                for cell in cohort["cells"]
            ]
    raise NotFoundError(f"run {code} has no cohort {cohort_period}")


def retention_below(db: Database, code: str, floor_percent: float = 50.0) -> list[Row]:
    """Cohorts whose latest observed retention is under the floor.

    Age-0-only cohorts are excluded: a cohort that started this
    period has not had a chance to churn yet, and flagging it would
    train operators to ignore the report.
    """
    if not 0.0 <= floor_percent <= 100.0:
        raise ValidationError(f"floor percent must be between 0 and 100: {floor_percent}")
    matrix = cohort_matrix(db, code)
    below: list[Row] = []
    for cohort in matrix["cohorts"]:
        cells: list[dict[str, Any]] = cohort["cells"]
        if len(cells) < 2:
            continue
        latest = cells[-1]
        if float(latest["retention_percent"]) < floor_percent:
            below.append(
                {
                    "cohort_period": cohort["cohort_period"],
                    "customers": cohort["customers"],
                    "age_periods": latest["age_periods"],
                    "retention_percent": latest["retention_percent"],
                    "floor_percent": floor_percent,
                }
            )
    return below
