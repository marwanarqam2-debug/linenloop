"""Database maintenance: analyse, vacuum, integrity, sizes, indexes.

Operations that change the file (ANALYZE, VACUUM, checkpoint) record
a ``maintenance_runs`` row with duration and before/after bytes, so
"did vacuuming help, and when did we last run it" has an answer.
They deliberately do not use ``@mutation``: VACUUM cannot run inside
a transaction, so each op runs first and records itself in a short
transaction afterwards -- a crash between the two loses the record,
never the database.

Read-only reports (sizes, indexes, recommendations) never write.
Table sizes use the ``dbstat`` virtual table when the SQLite build
has it and fall back to row counts with a clearly labelled estimate
when it does not.
"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, EnvironmentError_
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.resilience_common import (
    db_bytes,
    dump_json,
    fk_index_gaps,
    fragmentation_bps,
    pragma_int,
    require_fresh_target,
    table_counts,
    user_tables,
    wal_bytes,
)

OPS = ("analyse", "vacuum", "vacuum_into", "integrity", "checkpoint")
CHECKPOINT_MODES = ("passive", "full", "restart", "truncate")


def _record(
    db: Database,
    actor: str,
    code: str,
    op: str,
    started: float,
    before: int,
    detail: dict[str, Any],
) -> Row:
    """Persist one maintenance run; called after the op itself ran."""
    duration_ms = int((time.perf_counter() - started) * 1000)
    after = db_bytes(db)
    with db.write():
        ensure_new_code(db, "maintenance_runs", code, "maintenance run")
        cursor = db.execute(
            "INSERT INTO maintenance_runs (code, op, actor, ran_at, duration_ms,"
            " before_bytes, after_bytes, detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (code, op, actor, utc_now(), duration_ms, before, after, dump_json(detail)),
        )
        db.audit(
            actor,
            f"dbmaint.{op}",
            "maintenance_run",
            int(cursor.lastrowid or 0),
            {"code": code, "before_bytes": before, "after_bytes": after},
        )
    return get_run(db, code)


def _prepare(db: Database, actor: str, code: str) -> tuple[str, str, float, int]:
    actor = require_actor(actor)
    code = v.require_code(code)
    if db.query_one("SELECT id FROM maintenance_runs WHERE code = ?", (code,)):
        raise ConflictError(f"maintenance run code already exists: {code}")
    return actor, code, time.perf_counter(), db_bytes(db)


def get_run(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM maintenance_runs WHERE code = ?", code, "maintenance run"
    )


def list_runs(db: Database, op: str | None = None, limit: int = 500) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if op is not None:
        filters.append(("op", v.require_choice(op, OPS, "maintenance op")))
    return list_coded(db, "maintenance_runs", limit, *filters)


def analyse(db: Database, actor: str, code: str) -> Row:
    """ANALYZE: refresh the query planner's statistics."""
    actor, code, started, before = _prepare(db, actor, code)
    try:
        db.execute("ANALYZE")
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"analyse failed: {exc}") from exc
    stat_rows = 0
    if db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
    ):
        row = db.query_one("SELECT COUNT(*) AS n FROM sqlite_stat1")
        stat_rows = int(row["n"]) if row else 0
    return _record(db, actor, code, "analyse", started, before, {"stat_rows": stat_rows})


def vacuum(db: Database, actor: str, code: str) -> Row:
    """Plain VACUUM, recording size before and after.

    Refuses an in-memory database (nothing to reclaim) -- the check
    is explicit because VACUUM on ``:memory:`` silently succeeds and
    would record a meaningless run.
    """
    actor, code, started, before = _prepare(db, actor, code)
    if str(db.path) == ":memory:":
        raise EnvironmentError_("an in-memory database cannot be vacuumed")
    detail = {"freelist_before": pragma_int(db, "freelist_count")}
    try:
        db.execute("VACUUM")
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"vacuum failed: {exc}") from exc
    detail["freelist_after"] = pragma_int(db, "freelist_count")
    detail["reclaimed_bytes"] = before - db_bytes(db)
    return _record(db, actor, code, "vacuum", started, before, detail)


def vacuum_into(db: Database, actor: str, code: str, path: str) -> Row:
    """VACUUM INTO a fresh file: a compacted copy, original untouched.

    This is the safe way to take a backup-shaped copy of a live
    database; the target must not exist, so it can never clobber the
    previous copy by accident.
    """
    actor, code, started, before = _prepare(db, actor, code)
    target = require_fresh_target(path, "vacuum target")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        db.execute("VACUUM INTO ?", (str(target),))
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"vacuum into {path} failed: {exc}") from exc
    detail = {"path": str(target), "copy_bytes": target.stat().st_size}
    return _record(db, actor, code, "vacuum_into", started, before, detail)


def integrity_report(db: Database) -> dict[str, Any]:
    """Deep integrity: integrity_check, quick_check, foreign keys."""
    integrity_row = db.query_one("PRAGMA integrity_check")
    integrity = str(next(iter(integrity_row.values()))) if integrity_row else "no result"
    quick_row = db.query_one("PRAGMA quick_check")
    quick = str(next(iter(quick_row.values()))) if quick_row else "no result"
    violations = db.query("PRAGMA foreign_key_check")
    return {
        "integrity_check": integrity,
        "quick_check": quick,
        "foreign_key_violations": len(violations),
        "violations": [
            {"table": row["table"], "rowid": row["rowid"], "parent": row["parent"]}
            for row in violations[:50]
        ],
        "ok": integrity == "ok" and quick == "ok" and not violations,
    }


def integrity(db: Database, actor: str, code: str) -> Row:
    """Run the deep integrity check and record it as a maintenance op."""
    actor, code, started, before = _prepare(db, actor, code)
    report = integrity_report(db)
    run = _record(db, actor, code, "integrity", started, before, report)
    return {
        **run,
        "ok": report["ok"],
        "integrity_check": report["integrity_check"],
        "foreign_key_violations": report["foreign_key_violations"],
    }


def checkpoint(db: Database, actor: str, code: str, mode: str = "truncate") -> Row:
    """WAL checkpoint in a named mode, recording WAL size movement."""
    actor, code, started, before = _prepare(db, actor, code)
    mode = v.require_choice(mode, CHECKPOINT_MODES, "checkpoint mode")
    wal_before = wal_bytes(db)
    # The mode is an identifier, not a value: allowlisted above.
    row = db.query_one(f"PRAGMA wal_checkpoint({mode.upper()})")
    detail = {
        "mode": mode,
        "wal_bytes_before": wal_before,
        "wal_bytes_after": wal_bytes(db),
        "busy": int(row["busy"]) if row else 0,
        "log_pages": int(row["log"]) if row else 0,
        "checkpointed_pages": int(row["checkpointed"]) if row else 0,
    }
    return _record(db, actor, code, "checkpoint", started, before, detail)


def index_inventory(db: Database) -> list[dict[str, Any]]:
    """Every index with its table, columns and uniqueness."""
    rows = db.query(
        "SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index' ORDER BY tbl_name, name"
    )
    inventory: list[dict[str, Any]] = []
    for row in rows:
        name = str(row["name"])
        columns = [str(info["name"]) for info in db.query(f"PRAGMA index_info({name})")]
        listed = db.query(f"PRAGMA index_list({row['tbl_name']})")
        unique = any(str(entry["name"]) == name and int(entry["unique"]) for entry in listed)
        inventory.append(
            {
                "name": name,
                "table": row["tbl_name"],
                "columns": columns,
                "unique": unique,
                "origin": "auto" if row["sql"] is None else "explicit",
            }
        )
    return inventory


def redundant_indexes(db: Database) -> list[dict[str, Any]]:
    """Indexes made redundant by another index on the same table.

    An index is redundant when another index's column list starts
    with its whole column list (a prefix index serves every query the
    shorter one does), or duplicates it exactly. Unique indexes are
    never called redundant: they enforce a constraint, not just a
    lookup path, and dropping one changes what writes are legal.
    """
    inventory = index_inventory(db)
    redundant: list[dict[str, Any]] = []
    for candidate in inventory:
        if candidate["unique"]:
            continue
        for other in inventory:
            if other["name"] == candidate["name"] or other["table"] != candidate["table"]:
                continue
            columns: list[str] = candidate["columns"]
            other_columns: list[str] = other["columns"]
            if other_columns[: len(columns)] != columns:
                continue
            if len(other_columns) == len(columns) and other["name"] > candidate["name"]:
                # Exact duplicates: flag only the later name, once.
                continue
            redundant.append(
                {
                    "name": candidate["name"],
                    "table": candidate["table"],
                    "columns": columns,
                    "covered_by": other["name"],
                    "covered_by_columns": other_columns,
                }
            )
            break
    return redundant


def table_sizes(db: Database) -> list[dict[str, Any]]:
    """Per-table bytes via dbstat when available, else an estimate.

    The fallback spreads the logical database size across tables by
    row-count share and says so in ``method``: an estimate labelled
    as measured would send an operator hunting the wrong table.
    """
    counts = table_counts(db)
    try:
        rows = db.query("SELECT name, SUM(pgsize) AS bytes FROM dbstat GROUP BY name")
    except sqlite3.Error:
        rows = []
    measured = {str(row["name"]): int(row["bytes"] or 0) for row in rows}
    total_rows = sum(counts.values())
    total_bytes = db_bytes(db)
    sizes: list[dict[str, Any]] = []
    for name in user_tables(db):
        if name in measured:
            sizes.append(
                {"table": name, "rows": counts[name], "bytes": measured[name], "method": "dbstat"}
            )
        else:
            estimate = total_bytes * counts[name] // total_rows if total_rows else 0
            sizes.append(
                {
                    "table": name,
                    "rows": counts[name],
                    "bytes": estimate,
                    "method": "row_share_estimate",
                }
            )
    return sorted(sizes, key=lambda entry: (-int(entry["bytes"]), str(entry["table"])))


def recommendations(db: Database) -> list[dict[str, Any]]:
    """Actionable maintenance advice, each with its evidence number."""
    advice: list[dict[str, Any]] = []
    fragmentation = fragmentation_bps(db)
    if fragmentation >= 2000:
        advice.append(
            {
                "kind": "vacuum",
                "severity": "warn",
                "fragmentation_bps": fragmentation,
                "detail": "freelist is over 20% of pages; vacuum to reclaim space",
            }
        )
    elif fragmentation >= 500:
        advice.append(
            {
                "kind": "vacuum",
                "severity": "info",
                "fragmentation_bps": fragmentation,
                "detail": "freelist is over 5% of pages; vacuum at the next window",
            }
        )
    wal = wal_bytes(db)
    if wal > 16 * 1024 * 1024:
        advice.append(
            {
                "kind": "checkpoint",
                "severity": "warn",
                "wal_bytes": wal,
                "detail": "WAL sidecar is over 16 MiB; checkpoint (truncate)",
            }
        )
    gaps = fk_index_gaps(db)
    if gaps:
        advice.append(
            {
                "kind": "index",
                "severity": "warn",
                "gaps": len(gaps),
                "detail": "foreign-key columns without a leading index: "
                + ", ".join(f"{gap['table']}.{gap['column']}" for gap in gaps[:10]),
            }
        )
    redundant = redundant_indexes(db)
    if redundant:
        advice.append(
            {
                "kind": "drop_index",
                "severity": "info",
                "indexes": len(redundant),
                "detail": "redundant indexes slow writes: "
                + ", ".join(str(entry["name"]) for entry in redundant[:10]),
            }
        )
    has_stats = db.query_one(
        "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'sqlite_stat1'"
    )
    if has_stats is None:
        advice.append(
            {"kind": "analyse", "severity": "info", "detail": "no planner statistics; run analyse"}
        )
    if not advice:
        advice.append({"kind": "none", "severity": "ok", "detail": "no maintenance recommended"})
    return advice


def maintenance_summary(db: Database) -> dict[str, Any]:
    """One-screen maintenance state: sizes, fragmentation, last ops."""
    last_ops: dict[str, Any] = {}
    for op in OPS:
        row = db.query_one(
            "SELECT code, ran_at FROM maintenance_runs WHERE op = ?"
            " ORDER BY ran_at DESC, id DESC LIMIT 1",
            (op,),
        )
        last_ops[op] = {"code": row["code"], "ran_at": row["ran_at"]} if row else None
    return {
        "db_bytes": db_bytes(db),
        "wal_bytes": wal_bytes(db),
        "page_count": pragma_int(db, "page_count"),
        "page_size": pragma_int(db, "page_size"),
        "freelist_count": pragma_int(db, "freelist_count"),
        "fragmentation_bps": fragmentation_bps(db),
        "tables": len(user_tables(db)),
        "total_rows": sum(table_counts(db).values()),
        "last_ops": last_ops,
    }
