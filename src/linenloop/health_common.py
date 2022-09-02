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
) -> None:
    """Append a pass/fail check from a ``SELECT COUNT(*) AS n`` query."""
    row = db.query_one(sql)
    n = int(row["n"]) if row else 0
    checks.append(check(name, "ok" if n == 0 else "fail", ok if n == 0 else bad.format(n=n)))
