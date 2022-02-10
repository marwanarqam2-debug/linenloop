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
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from linenloop.errors import EnvironmentError_, ValidationError
from linenloop.observability import get_logger, log_event

logger = get_logger("db")

Row = dict[str, Any]

MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        1,
        """
        CREATE TABLE customers (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            kind TEXT NOT NULL,
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            address TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'active',
            credit_limit_cents INTEGER NOT NULL DEFAULT 0,
            payment_terms_days INTEGER NOT NULL DEFAULT 30,
            created_at TEXT NOT NULL
        );
        CREATE TABLE items (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            size_label TEXT NOT NULL DEFAULT '',
            fabric TEXT NOT NULL DEFAULT '',
            weight_grams INTEGER NOT NULL DEFAULT 0,
            rental_cents INTEGER NOT NULL,
            replacement_cents INTEGER NOT NULL,
            wash_program TEXT NOT NULL DEFAULT 'standard',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL
        );
        CREATE TABLE contracts (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            starts_on TEXT NOT NULL,
            ends_on TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            delivery_weekdays TEXT NOT NULL DEFAULT 'mon,wed,fri',
            minimum_charge_cents INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE contract_lines (
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            par_level INTEGER NOT NULL,
            rental_cents INTEGER,
            PRIMARY KEY (contract_id, item_id)
        );
        CREATE TABLE stock_balances (
            item_id INTEGER NOT NULL REFERENCES items(id),
            location TEXT NOT NULL,
            -- 0 means "not at a customer site"; a sentinel rather than NULL
            -- so the primary key actually deduplicates plant-side pools.
            customer_id INTEGER NOT NULL DEFAULT 0,
            quantity INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (item_id, location, customer_id)
        );
        CREATE TABLE stock_movements (
            id INTEGER PRIMARY KEY,
            item_id INTEGER NOT NULL REFERENCES items(id),
            from_location TEXT NOT NULL,
            to_location TEXT NOT NULL,
            customer_id INTEGER REFERENCES customers(id),
            quantity INTEGER NOT NULL,
            reason TEXT NOT NULL,
            actor TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE deliveries (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            contract_id INTEGER NOT NULL REFERENCES contracts(id),
            scheduled_on TEXT NOT NULL,
            route_name TEXT NOT NULL DEFAULT '',
            driver TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            created_at TEXT NOT NULL
        );
        CREATE TABLE delivery_lines (
            delivery_id INTEGER NOT NULL REFERENCES deliveries(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            kind TEXT NOT NULL,
            quantity_planned INTEGER NOT NULL,
            quantity_actual INTEGER,
            PRIMARY KEY (delivery_id, item_id, kind)
        );
        CREATE TABLE wash_batches (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            program TEXT NOT NULL,
            machine TEXT NOT NULL DEFAULT '',
            capacity_grams INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            created_at TEXT NOT NULL,
            finished_at TEXT
        );
        CREATE TABLE wash_lines (
            batch_id INTEGER NOT NULL REFERENCES wash_batches(id),
            item_id INTEGER NOT NULL REFERENCES items(id),
            quantity INTEGER NOT NULL,
            PRIMARY KEY (batch_id, item_id)
        );
        CREATE TABLE invoices (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            subtotal_cents INTEGER NOT NULL DEFAULT 0,
            tax_cents INTEGER NOT NULL DEFAULT 0,
            total_cents INTEGER NOT NULL DEFAULT 0,
            issued_on TEXT,
            due_on TEXT,
            created_at TEXT NOT NULL
        );
        CREATE TABLE invoice_lines (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            item_id INTEGER REFERENCES items(id),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            unit_cents INTEGER NOT NULL,
            amount_cents INTEGER NOT NULL
        );
        CREATE TABLE payments (
            id INTEGER PRIMARY KEY,
            invoice_id INTEGER NOT NULL REFERENCES invoices(id),
            amount_cents INTEGER NOT NULL,
            method TEXT NOT NULL,
            reference TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE TABLE audit_log (
            id INTEGER PRIMARY KEY,
            actor TEXT NOT NULL,
            action TEXT NOT NULL,
            entity TEXT NOT NULL,
            entity_id INTEGER,
            detail TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_contracts_customer ON contracts(customer_id);
        CREATE INDEX idx_deliveries_contract ON deliveries(contract_id, scheduled_on);
        CREATE INDEX idx_invoices_customer ON invoices(customer_id, status);
        CREATE INDEX idx_movements_item ON stock_movements(item_id, created_at);
        CREATE INDEX idx_audit_entity ON audit_log(entity, entity_id);
        """,
    ),
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def require_actor(actor: str | None) -> str:
    cleaned = (actor or "").strip()
    if not cleaned:
        raise ValidationError(
            "an actor is required for mutations: pass --actor or set LINENLOOP_ACTOR"
        )
    return cleaned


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
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA journal_mode = WAL")

    def close(self) -> None:
        self._conn.close()

    def migrate(self) -> int:
        """Apply pending migrations atomically; return the schema version."""
        versions = [version for version, _ in MIGRATIONS]
        if versions != list(range(1, len(versions) + 1)):
            raise EnvironmentError_("migration versions are not contiguous from 1")
        self._conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
        row = self._conn.execute("SELECT version FROM schema_version").fetchone()
        current = int(row[0]) if row else 0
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
