"""Scale snapshots, growth, index coverage and query plans.

Growth is only visible against a previous measurement, so snapshots
pin per-table row counts and logical database bytes under a code an
operator can reference later ("growth since SCALE-2027-01"). The
explain helper answers "why is this query slow" without handing the
operator a raw SQL prompt against production data: one SELECT, no
semicolons, no writes, parameters bound -- and SCAN steps are called
out as warnings because a full scan on a growing table is next
quarter's outage arriving early.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded
from linenloop.resilience_common import (
    db_bytes,
    dump_json,
    fk_index_gaps,
    load_json_object,
    table_counts,
)

_FORBIDDEN = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|vacuum|"
    r"replace|truncate|grant|revoke)\b",
    re.IGNORECASE,
)


@mutation
def take_snapshot(db: Database, actor: str, code: str) -> Row:
    """Pin current row counts and database bytes under ``code``."""
    code = v.require_code(code)
    ensure_new_code(db, "scale_snapshots", code, "scale snapshot")
    counts = table_counts(db)
    insert_coded(
        db,
        actor,
        "scale_snapshots",
        "scale_snapshot",
        {
            "code": code,
            "taken_at": utc_now(),
            "actor": actor,
            "counts": dump_json(counts),
            "db_bytes": db_bytes(db),
        },
        {"code": code, "total_rows": sum(counts.values())},
        action="scale.snapshot",
    )
    return get_snapshot(db, code)


def get_snapshot(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM scale_snapshots WHERE code = ?", code, "scale snapshot")


def list_snapshots(db: Database, limit: int = 500) -> list[Row]:
    return list_coded(db, "scale_snapshots", limit)


def _snapshot_pair(db: Database, code: str | None) -> tuple[Row, Row | None]:
    """(current, previous) snapshots, or raise when there are none."""
    if code is not None:
        current = get_snapshot(db, code)
        previous = db.query_one(
            "SELECT * FROM scale_snapshots WHERE id < ? ORDER BY id DESC LIMIT 1",
            (int(current["id"]),),
        )
        return current, previous
    rows = db.query("SELECT * FROM scale_snapshots ORDER BY id DESC LIMIT 2")
    if not rows:
        raise NotFoundError("no scale snapshots recorded yet")
    return rows[0], rows[1] if len(rows) == 2 else None


def growth(db: Database, code: str | None = None) -> dict[str, Any]:
    """Row growth from the previous snapshot to ``code`` (or latest).

    With only one snapshot the comparison is against empty, which is
    still the honest answer for a first measurement. ``delta_bps``
    is None when the previous count is zero and rows appeared: a
    growth rate from nothing is not a number, it is a new table.
    """
    current, previous = _snapshot_pair(db, code)
    now_counts = load_json_object(str(current["counts"]), "snapshot counts")
    before_counts = load_json_object(str(previous["counts"]), "snapshot counts") if previous else {}
    tables: list[dict[str, Any]] = []
    for name in sorted(set(now_counts) | set(before_counts)):
        before = int(before_counts.get(name, 0))
        after = int(now_counts.get(name, 0))
        delta = after - before
        tables.append(
            {
                "table": name,
                "before": before,
                "after": after,
                "delta": delta,
                "delta_bps": delta * 10000 // before if before else None,
            }
        )
    tables.sort(key=lambda entry: (-abs(int(entry["delta"])), str(entry["table"])))
    before_bytes = int(previous["db_bytes"]) if previous else 0
    after_bytes = int(current["db_bytes"])
    return {
        "code": current["code"],
        "taken_at": current["taken_at"],
        "previous_code": previous["code"] if previous else "",
        "previous_taken_at": previous["taken_at"] if previous else "",
        "tables": tables,
        "total_before": sum(int(t["before"]) for t in tables),
        "total_after": sum(int(t["after"]) for t in tables),
        "total_delta": sum(int(t["delta"]) for t in tables),
        "db_bytes_before": before_bytes,
        "db_bytes_after": after_bytes,
        "db_bytes_delta": after_bytes - before_bytes,
    }


def largest_tables(db: Database, limit: int = 20) -> list[dict[str, Any]]:
    """Tables by row count, with share of all rows in bps."""
    v.require_int(limit, "limit", 1, 1000)
    counts = table_counts(db)
    total = sum(counts.values())
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return [
        {
            "table": name,
            "rows": rows,
            "share_bps": rows * 10000 // total if total else 0,
        }
        for name, rows in ranked[:limit]
    ]


def index_coverage(db: Database) -> dict[str, Any]:
    """FK columns without a leading index, with the totals behind it."""
    gaps = fk_index_gaps(db)
    fk_total = 0
    for row in db.query(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ):
        fk_total += len(db.query(f"PRAGMA foreign_key_list({row['name']})"))
    return {
        "foreign_keys": fk_total,
        "gaps": gaps,
        "gap_count": len(gaps),
        "covered_bps": (fk_total - len(gaps)) * 10000 // fk_total if fk_total else 10000,
    }


def explain(db: Database, sql: str, params: Sequence[Any] = ()) -> dict[str, Any]:
    """Query plan for one read-only SELECT, with scan warnings.

    The allowlist is deliberately narrow: a single statement starting
    with SELECT (or WITH ... SELECT), no semicolons anywhere, no
    write/DDL keywords even inside a CTE. That is enough to diagnose
    a slow report and not enough to mutate anything through it.
    """
    cleaned = v.require_text(sql, "sql", max_length=10000).strip()
    if ";" in cleaned:
        raise ValidationError("explain takes a single statement without semicolons")
    lowered = cleaned.lower()
    if not (lowered.startswith("select ") or lowered.startswith("with ")):
        raise ValidationError("explain only accepts SELECT statements")
    if lowered.startswith("with ") and " select " not in lowered:
        raise ValidationError("explain only accepts SELECT statements")
    forbidden = _FORBIDDEN.search(cleaned)
    if forbidden:
        raise ValidationError(f"explain refuses the keyword {forbidden.group(0)!r}")
    rows = db.query(f"EXPLAIN QUERY PLAN {cleaned}", tuple(params))
    plan = [{"id": row["id"], "parent": row["parent"], "detail": row["detail"]} for row in rows]
    warnings: list[str] = []
    for step in plan:
        detail = str(step["detail"])
        if "SCAN" in detail and "USING" not in detail:
            warnings.append(f"full table scan: {detail}")
        if "USE TEMP B-TREE" in detail:
            warnings.append(f"temporary b-tree (sort/group without index): {detail}")
    return {"sql": cleaned, "plan": plan, "warnings": warnings, "ok": not warnings}


def scale_summary(db: Database) -> dict[str, Any]:
    """One-screen scale state: totals, largest, coverage, snapshots."""
    counts = table_counts(db)
    snapshot = db.query_one("SELECT code, taken_at FROM scale_snapshots ORDER BY id DESC LIMIT 1")
    return {
        "tables": len(counts),
        "total_rows": sum(counts.values()),
        "db_bytes": db_bytes(db),
        "largest": largest_tables(db, 5),
        "index_gap_count": len(fk_index_gaps(db)),
        "latest_snapshot": snapshot["code"] if snapshot else "",
        "latest_snapshot_at": snapshot["taken_at"] if snapshot else "",
    }
