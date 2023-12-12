"""Shared doctor-check plumbing for health and its domain siblings."""

from __future__ import annotations

from typing import Any

from linenloop.db import Database


def check(name: str, status: str, detail: str) -> dict[str, Any]:
    return {"name": name, "status": status, "detail": detail}


def count_check(
    db: Database,
    checks: list[dict[str, Any]],
    name: str,
    sql: str,
    ok: str,
    bad: str,
    status: str = "fail",
) -> None:
    """Append a check from a ``SELECT COUNT(*) AS n`` query.

    A non-zero count reports ``status`` -- ``fail`` for broken
    invariants, ``warn`` for states an operator should clear but
    that do not corrupt anything (open downtime, unresolved errors).
    """
    row = db.query_one(sql)
    n = int(row["n"]) if row else 0
    checks.append(check(name, "ok" if n == 0 else status, ok if n == 0 else bad.format(n=n)))


# One declared doctor check: the table whose presence enables it, its
# name, the COUNT query, the ok/bad details, and the non-ok status.
CountCheckSpec = tuple[str, str, str, str, str, str]


def fail(table: str, name: str, sql: str, ok: str, bad: str) -> CountCheckSpec:
    """Declare a broken-invariant check (non-zero count fails doctor)."""
    return (table, name, sql, ok, bad, "fail")


def warn(table: str, name: str, sql: str, ok: str, bad: str) -> CountCheckSpec:
    """Declare an operator-attention check (non-zero count warns)."""
    return (table, name, sql, ok, bad, "warn")


def run_count_checks(
    db: Database, table_set: set[str], specs: tuple[CountCheckSpec, ...]
) -> list[dict[str, Any]]:
    """Run declared count checks whose guard table exists.

    Health modules declare their checks as data -- one spec per
    invariant -- and this loop is the only place that knows how a
    spec becomes a doctor result, so guard handling and status
    mapping cannot drift between domains.
    """
    checks: list[dict[str, Any]] = []
    for table, name, sql, ok, bad, status in specs:
        if table in table_set:
            count_check(db, checks, name, sql, ok, bad, status=status)
    return checks
