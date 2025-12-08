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
    pragma_int,
    require_fresh_target,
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
