"""Locking helpers: retry, pragmas, optimistic updates, ordering.

SQLite serialises writers; under concurrent CLI use that surfaces as
``database is locked``. The helpers here make that a managed event
instead of a crash: ``with_retry`` re-runs a unit of work with
bounded backoff and raises a typed error when the lock outlasts the
budget, ``apply_pragmas`` sets busy-timeout/synchronous deliberately
rather than by driver default, and ``update_if_unchanged`` gives
coded entities optimistic concurrency on their timestamp token so
two operators editing the same record cannot silently lose one edit.

Batch updates sort codes before touching rows: every writer taking
row locks in the same global order cannot deadlock against another
batch, which is the cheapest deadlock prevention there is.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from typing import Any, TypeVar

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, EnvironmentError_, NotFoundError
from linenloop.resilience_common import require_table, table_columns

T = TypeVar("T")
SYNCHRONOUS_MODES = ("off", "normal", "full", "extra")
# Columns an optimistic update may never rewrite: identity and the
# token itself are the mechanism, not payload.
_PROTECTED_COLUMNS = frozenset({"id", "code", "created_at", "updated_at"})


class LockTimeoutError(EnvironmentError_):
    """The database stayed locked past the retry budget."""

    code = "lock_timeout"


def _is_lock_error(exc: sqlite3.Error) -> bool:
    message = str(exc).lower()
    return "locked" in message or "busy" in message


def with_retry(fn: Callable[[], T], attempts: int = 5, backoff_ms: int = 50) -> T:
    """Run ``fn``, retrying SQLite lock contention with backoff.

    Only locked/busy ``OperationalError``\\ s retry; any other error
    is the caller's real failure and propagates immediately, because
    retrying a constraint violation just fails slower. Backoff
    doubles per attempt and is capped, so the worst case is bounded
    and known: ``attempts`` tries, at most ~``backoff_ms * 2**n`` of
    sleeping. Exhaustion raises :class:`LockTimeoutError`.
    """
    v.require_int(attempts, "attempts", 1, 100)
    v.require_int(backoff_ms, "backoff ms", 0, 60000)
    delay_ms = backoff_ms
    last: sqlite3.Error | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not _is_lock_error(exc):
                raise
            last = exc
            if attempt == attempts:
                break
            if delay_ms:
                time.sleep(min(delay_ms, 5000) / 1000)
            delay_ms = delay_ms * 2 if delay_ms else 10
    raise LockTimeoutError(f"database stayed locked after {attempts} attempt(s): {last}") from last


def apply_pragmas(
    db: Database, busy_timeout_ms: int = 5000, synchronous: str = "normal"
) -> dict[str, Any]:
    """Set busy-timeout and synchronous mode; return the read-back.

    WAL plus ``synchronous=NORMAL`` is the sane operating point for
    this workload (durable across process crashes, fsync-light);
    ``FULL``/``EXTRA`` are there for operators who would rather pay
    latency than reason about power loss. Values are validated
    before interpolation because PRAGMAs take identifiers, not bound
    parameters, for the synchronous mode.
    """
    v.require_int(busy_timeout_ms, "busy timeout ms", 0, 300000)
    mode = v.require_choice(synchronous, SYNCHRONOUS_MODES, "synchronous mode")
    db.execute(f"PRAGMA busy_timeout = {busy_timeout_ms}")
    db.execute(f"PRAGMA synchronous = {mode.upper()}")
    timeout_row = db.query_one("PRAGMA busy_timeout")
    sync_row = db.query_one("PRAGMA synchronous")
    journal_row = db.query_one("PRAGMA journal_mode")
    return {
        "busy_timeout_ms": int(next(iter(timeout_row.values()))) if timeout_row else 0,
        "synchronous": mode,
        "synchronous_value": int(next(iter(sync_row.values()))) if sync_row else 0,
        "journal_mode": str(next(iter(journal_row.values()))) if journal_row else "",
    }


def _version_column(db: Database, table: str) -> str:
    columns = table_columns(db, table)
    if "updated_at" in columns:
        return "updated_at"
    if "created_at" in columns:
        return "created_at"
    raise ConflictError(f"table {table} has no timestamp token for optimistic locking")


def _validate_changes(db: Database, table: str, changes: Mapping[str, Any]) -> list[str]:
    if not changes:
        raise ConflictError("optimistic update needs at least one change")
    columns = set(table_columns(db, table))
    names = sorted(changes)
    for name in names:
        if name in _PROTECTED_COLUMNS or name not in columns:
            raise ConflictError(f"column {name!r} is not updatable on {table}")
    return names


@mutation
def update_if_unchanged(
    db: Database,
    actor: str,
    table: str,
    code: str,
    expected_updated_at: str,
    changes: Mapping[str, Any],
) -> Row:
    """Update a coded row only if its timestamp token still matches.

    The token is ``updated_at`` where the table has one, else
    ``created_at`` (most coded tables): a concurrent writer who
    rewrites the row through this helper stamps a fresh token when
    ``updated_at`` exists, and any writer who touches the token
    column at all invalidates a stale editor. A mismatch is a
    conflict naming both tokens, never a silent overwrite. Table
    and column identifiers are validated against the live schema;
    values are always bound parameters.
    """
    table = require_table(db, table)
    code = v.require_code(code)
    version_col = _version_column(db, table)
    names = _validate_changes(db, table, changes)
    current = db.query_one(
        f"SELECT * FROM {table} WHERE code = ?",  # noqa: S608 - schema allowlist
        (code,),
    )
    if current is None:
        raise NotFoundError(f"no such {table} record: {code}")
    assignments = ", ".join(f"{name} = ?" for name in names)
    params: list[Any] = [changes[name] for name in names]
    if version_col == "updated_at":
        assignments += ", updated_at = ?"
        params.append(datetime.now(timezone.utc).isoformat(timespec="microseconds"))
    cursor = db.execute(
        f"UPDATE {table} SET {assignments} WHERE code = ? AND {version_col} = ?",  # noqa: S608
        (*params, code, expected_updated_at),
    )
    if cursor.rowcount == 0:
        raise ConflictError(
            f"{table} {code} changed since it was read: token is "
            f"{current[version_col]!r}, expected {expected_updated_at!r}"
        )
    db.audit(
        actor,
        "concurrency.update",
        table,
        int(current["id"]) if current.get("id") is not None else None,
        {"code": code, "columns": names},
    )
    updated = db.query_one(f"SELECT * FROM {table} WHERE code = ?", (code,))  # noqa: S608  # noqa: S608
    return updated or {}


def batch_update_order(codes: list[str]) -> list[str]:
    """The deadlock-free order for a batch: sorted, de-duplicated.

    Duplicates are refused rather than merged: two updates to one
    record in a batch is an operator error, and picking a winner
    silently is how edits get lost.
    """
    cleaned = [v.require_code(code) for code in codes]
    if len(set(cleaned)) != len(cleaned):
        raise ConflictError("batch update names a code twice")
    return sorted(cleaned)


@mutation
def apply_batch_updates(
    db: Database,
    actor: str,
    table: str,
    updates: Mapping[str, tuple[str, Mapping[str, Any]]],
) -> list[Row]:
    """Apply optimistic updates to many codes in sorted order.

    ``updates`` maps code -> (expected token, changes). The whole
    batch is one transaction: one stale record rolls back every
    earlier update, so a batch is never half-applied.
    """
    results: list[Row] = []
    for code in batch_update_order(list(updates)):
        expected, changes = updates[code]
        results.append(update_if_unchanged(db, actor, table, code, expected, changes))
    return results


def lock_status(db: Database) -> dict[str, Any]:
    """Current locking configuration, for doctor/CLI display."""
    timeout_row = db.query_one("PRAGMA busy_timeout")
    journal_row = db.query_one("PRAGMA journal_mode")
    sync_row = db.query_one("PRAGMA synchronous")
    return {
        "busy_timeout_ms": int(next(iter(timeout_row.values()))) if timeout_row else 0,
        "journal_mode": str(next(iter(journal_row.values()))) if journal_row else "",
        "synchronous_value": int(next(iter(sync_row.values()))) if sync_row else 0,
    }
