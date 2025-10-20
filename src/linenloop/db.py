"""SQLite persistence: connection handling, migrations, transactions, audit.

Design rules enforced here:

* one transaction boundary per multi-row write -- :meth:`Database.write`
  opens ``BEGIN IMMEDIATE`` so check-then-write rules re-read inside the
  lock, and nested calls join the outer transaction instead of committing
  early;
* migrations are append-only and contiguity-checked, applied atomically;
* the database file is created ``0600`` because it holds customer pricing;
* every mutation is audited with a required, non-blank actor. The actor is
  attribution, not authentication (see ``docs/security.md``).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from functools import wraps
from pathlib import Path
from typing import Any, ParamSpec, TypeVar, cast

from linenloop.errors import EnvironmentError_, ValidationError
from linenloop.observability import get_logger, log_event

logger = get_logger("db")

# Latest schema version this build knows. Kept as a literal so an
# up-to-date database never imports the migration scripts; guarded
# against MIGRATIONS by tests/test_db.py.
SCHEMA_VERSION = 62

Row = dict[str, Any]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def require_actor(actor: str | None) -> str:
    cleaned = (actor or "").strip()
    if not cleaned:
        raise ValidationError(
            "an actor is required for mutations: pass --actor or set LINENLOOP_ACTOR"
        )
    return cleaned


_P = ParamSpec("_P")
_R = TypeVar("_R")


def mutation(fn: Callable[_P, _R]) -> Callable[_P, _R]:
    """Write choke point for domain mutations.

    Every mutating domain function takes ``(db, actor, ...)``; this
    decorator enforces the two invariants they all share -- a non-blank
    actor for the audit trail, and one transaction boundary (nested
    mutations join the outer transaction) -- so neither can be forgotten
    by a new function. Functions that must commit before raising (the
    partial-import path) deliberately do not use it.
    """

    @wraps(fn)
    def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
        db = cast("Database", args[0])
        actor = require_actor(cast("str | None", args[1]))
        with db.write():
            return fn(db, actor, *args[2:], **kwargs)  # type: ignore[arg-type]

    return cast("Callable[_P, _R]", wrapper)


class Database:
    """A thin, explicit wrapper over one SQLite database file."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._depth = 0
        try:
            if str(path) != ":memory:":
                self.path.parent.mkdir(parents=True, exist_ok=True)
                existed = self.path.exists()
                self._conn = sqlite3.connect(str(self.path))
                if not existed:
                    os.chmod(self.path, 0o600)
            else:
                self._conn = sqlite3.connect(":memory:")
        except (OSError, sqlite3.Error) as exc:
            raise EnvironmentError_(f"cannot open database {path}: {exc}") from exc
        self._conn.row_factory = sqlite3.Row
        try:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA journal_mode = WAL")
        except sqlite3.Error as exc:
            # A corrupt or non-SQLite file only fails here, on first use;
            # surface it as the typed environment error, not a traceback.
            self._conn.close()
            raise EnvironmentError_(f"cannot open database {path}: {exc}") from exc

    def close(self) -> None:
        self._conn.close()

    def migrate(self) -> int:
        """Apply pending migrations atomically; return the schema version."""
        self._conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = self._conn.execute("SELECT version FROM schema_version").fetchone()
        current = int(row[0]) if row else 0
        if current == SCHEMA_VERSION:
            return current
        if current > SCHEMA_VERSION:
            raise EnvironmentError_(
                f"database schema version {current} is newer than this build"
                f" ({SCHEMA_VERSION}); refusing to run against it"
            )
        from linenloop.migrations import MIGRATIONS

        versions = [version for version, _ in MIGRATIONS]
        if versions != list(range(1, len(versions) + 1)):
            raise EnvironmentError_("migration versions are not contiguous from 1")
        for version, script in MIGRATIONS:
            if version <= current:
                continue
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                # Split with sqlite3.complete_statement, not on ';', so
                # semicolons inside comments or strings cannot truncate a
                # statement mid-way.
                pending = ""
                for line in script.splitlines(keepends=True):
                    pending += line
                    if sqlite3.complete_statement(pending):
                        if pending.strip().strip(";").strip():
                            self._conn.execute(pending)
                        pending = ""
                if pending.strip():
                    raise EnvironmentError_(
                        f"migration {version} has an incomplete final statement"
                    )
                self._conn.execute("DELETE FROM schema_version")
                self._conn.execute("INSERT INTO schema_version (version) VALUES (?)", (version,))
                self._conn.execute("COMMIT")
            except sqlite3.Error as exc:
                self._conn.execute("ROLLBACK")
                raise EnvironmentError_(f"migration {version} failed: {exc}") from exc
            current = version
            log_event(logger, logging.INFO, "schema.migrated", f"applied migration {version}")
        return current

    @contextmanager
    def write(self) -> Iterator[None]:
        """One transaction boundary; nested calls join the outer transaction."""
        if self._depth > 0:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        self._conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        else:
            self._conn.execute("COMMIT")
        finally:
            self._depth = 0

    def execute(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        return self._conn.execute(sql, params)

    def executemany(self, sql: str, rows: Sequence[Sequence[Any]]) -> sqlite3.Cursor:
        """Bulk-insert rows in the caller's transaction (load fixtures)."""
        return self._conn.executemany(sql, rows)

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[Row]:
        return [dict(row) for row in self._conn.execute(sql, params).fetchall()]

    def query_one(self, sql: str, params: Sequence[Any] = ()) -> Row | None:
        row = self._conn.execute(sql, params).fetchone()
        return dict(row) if row is not None else None

    def audit(
        self,
        actor: str,
        action: str,
        entity: str,
        entity_id: int | None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        self._conn.execute(
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                require_actor(actor),
                action,
                entity,
                entity_id,
                json.dumps(detail or {}, sort_keys=True),
                utc_now(),
            ),
        )
