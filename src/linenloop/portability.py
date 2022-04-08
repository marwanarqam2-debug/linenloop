"""Import, export, backup and restore.

Export is a complete JSON snapshot of the operational tables. Import
applies a snapshot in one transaction with a savepoint per row: a bad row
is reported by position and skipped, a crash rolls the whole file back,
and partial success is reported as partial -- never as success. Unknown
fields in imported rows are refused, so a typo cannot silently drop data.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from linenloop.db import Database, require_actor
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.observability import get_logger, log_event

logger = get_logger("portability")

TABLES: dict[str, tuple[str, ...]] = {
    "customers": (
        "id",
        "code",
        "name",
        "kind",
        "email",
        "phone",
        "address",
        "status",
        "credit_limit_cents",
        "payment_terms_days",
        "created_at",
    ),
    "items": (
        "id",
        "code",
        "name",
        "category",
        "size_label",
        "fabric",
        "weight_grams",
        "rental_cents",
        "replacement_cents",
        "wash_program",
        "status",
        "created_at",
    ),
    "plants": (
        "id",
        "code",
        "name",
        "address",
        "latitude",
        "longitude",
        "daily_capacity_grams",
        "is_default",
        "status",
        "created_at",
    ),
    "machines": (
        "id",
        "code",
        "plant_id",
        "name",
        "kind",
        "capacity_grams",
        "programs",
        "status",
        "cycle_count",
        "installed_on",
        "created_at",
    ),
    "maintenance_schedules": (
        "id",
        "machine_id",
        "name",
        "interval_days",
        "interval_cycles",
        "last_done_on",
        "last_cycle_count",
        "next_due_on",
        "created_at",
    ),
    "maintenance_events": (
        "id",
        "machine_id",
        "schedule_id",
        "kind",
        "started_at",
        "ended_at",
        "downtime_minutes",
        "cost_cents",
        "notes",
        "actor",
        "created_at",
    ),
    "customer_sites": (
        "id",
        "customer_id",
        "code",
        "name",
        "address",
        "access_notes",
        "window_start",
        "window_end",
        "latitude",
        "longitude",
        "status",
        "created_at",
    ),
    "contacts": (
        "id",
        "customer_id",
        "site_id",
        "name",
        "role",
        "email",
        "phone",
        "is_primary",
        "status",
        "created_at",
    ),
    "contracts": (
        "id",
        "code",
        "customer_id",
        "site_id",
        "plant_id",
        "starts_on",
        "ends_on",
        "status",
        "delivery_weekdays",
        "minimum_charge_cents",
        "created_at",
    ),
    "contract_lines": ("contract_id", "item_id", "par_level", "rental_cents"),
    "rate_cards": ("id", "code", "name", "status", "created_at"),
    "rate_card_lines": ("card_id", "item_id", "min_quantity", "rental_cents"),
    "contract_rate_cards": (
        "contract_id",
        "rate_card_id",
        "effective_from",
        "effective_to",
        "note",
        "created_at",
    ),
    "vehicles": (
        "id",
        "code",
        "name",
        "registration",
        "capacity_grams",
        "capacity_pieces",
        "status",
        "created_at",
    ),
    "stock_balances": ("item_id", "location", "customer_id", "plant_id", "quantity"),
    "deliveries": (
        "id",
        "code",
        "contract_id",
        "scheduled_on",
        "route_name",
        "driver",
        "plant_id",
        "status",
        "created_at",
    ),
    "delivery_lines": (
        "delivery_id",
        "item_id",
        "kind",
        "quantity_planned",
        "quantity_actual",
        "quantity_damaged",
    ),
    "routes": (
        "id",
        "code",
        "name",
        "scheduled_on",
        "vehicle_id",
        "driver",
        "depot_latitude",
        "depot_longitude",
        "status",
        "created_at",
    ),
    "route_stops": ("id", "route_id", "delivery_id", "sequence", "status", "notes"),
    "wash_batches": (
        "id",
        "code",
        "program",
        "machine",
        "capacity_grams",
        "plant_id",
        "machine_id",
        "status",
        "created_at",
        "finished_at",
    ),
    "wash_lines": ("batch_id", "item_id", "quantity"),
    "stock_movements": (
        "id",
        "item_id",
        "from_location",
        "to_location",
        "customer_id",
        "quantity",
        "reason",
        "actor",
        "created_at",
        "from_plant_id",
        "to_plant_id",
    ),
    "transfers": (
        "id",
        "code",
        "from_plant_id",
        "to_plant_id",
        "status",
        "scheduled_on",
        "driver",
        "notes",
        "dispatched_at",
        "received_at",
        "created_at",
    ),
    "transfer_lines": (
        "transfer_id",
        "item_id",
        "quantity",
        "received_quantity",
        "damaged_quantity",
        "lost_quantity",
        "returned_quantity",
    ),
    "repair_orders": (
        "id",
        "code",
        "plant_id",
        "status",
        "opened_on",
        "completed_at",
        "labour_rate_cents_per_hour",
        "notes",
        "created_at",
    ),
    "repair_lines": (
        "order_id",
        "item_id",
        "quantity",
        "inspected_quantity",
        "repairable_quantity",
        "repaired_quantity",
        "condemned_quantity",
        "returned_quantity",
        "labour_minutes",
        "parts_cents",
    ),
    "invoices": (
        "id",
        "code",
        "customer_id",
        "period_start",
        "period_end",
        "status",
        "subtotal_cents",
        "tax_cents",
        "total_cents",
        "issued_on",
        "due_on",
        "created_at",
    ),
    "invoice_lines": (
        "id",
        "invoice_id",
        "item_id",
        "description",
        "quantity",
        "unit_cents",
        "amount_cents",
    ),
    "charges": (
        "id",
        "code",
        "customer_id",
        "delivery_id",
        "item_id",
        "kind",
        "quantity",
        "unit_cents",
        "amount_cents",
        "status",
        "reason",
        "incurred_on",
        "invoice_id",
        "created_at",
    ),
    "payments": (
        "id",
        "invoice_id",
        "amount_cents",
        "method",
        "reference",
        "paid_on",
        "created_at",
    ),
    "audit_log": ("id", "actor", "action", "entity", "entity_id", "detail", "created_at"),
}
EXPORT_FORMAT = "linenloop-export"
EXPORT_VERSION = 9


def export_snapshot(db: Database) -> dict[str, Any]:
    snapshot: dict[str, Any] = {"format": EXPORT_FORMAT, "version": EXPORT_VERSION}
    for table, columns in TABLES.items():
        snapshot[table] = db.query(
            f"SELECT {', '.join(columns)} FROM {table}"  # noqa: S608 - closed allowlist
        )
    return snapshot


def write_export(db: Database, path: str | Path) -> Path:
    target = Path(path)
    try:
        target.write_text(
            json.dumps(export_snapshot(db), indent=2, sort_keys=True), encoding="utf-8"
        )
        os.chmod(target, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write export {path}: {exc}") from exc
    return target


def import_snapshot(db: Database, actor: str, snapshot: dict[str, Any]) -> dict[str, Any]:
    actor = require_actor(actor)
    if snapshot.get("format") != EXPORT_FORMAT:
        raise ValidationError("not a linenloop export file")
    version = snapshot.get("version")
    # Older exports import cleanly: tables they predate simply stay empty,
    # while a newer export may carry data this build cannot represent.
    if not isinstance(version, int) or not 1 <= version <= EXPORT_VERSION:
        raise ValidationError(f"unsupported export version: {version!r}")
    unknown_tables = set(snapshot) - set(TABLES) - {"format", "version"}
    if unknown_tables:
        raise ValidationError(f"unknown tables in export: {sorted(unknown_tables)}")
    imported: dict[str, int] = {}
    failures: list[str] = []
    with db.write():
        for table, columns in TABLES.items():
            rows = snapshot.get(table, [])
            if not isinstance(rows, list):
                raise ValidationError(f"{table} must be a list of rows")
            imported[table] = 0
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    failures.append(f"{table}[{index}]: row is not an object")
                    continue
                unknown = set(row) - set(columns)
                if unknown:
                    failures.append(f"{table}[{index}]: unknown fields {sorted(unknown)}")
                    continue
                present = [column for column in columns if column in row]
                placeholders = ", ".join("?" for _ in present)
                sql = (
                    f"INSERT INTO {table} ({', '.join(present)})"  # noqa: S608
                    f" VALUES ({placeholders})"
                )
                db.execute("SAVEPOINT import_row")
                try:
                    db.execute(sql, [row[column] for column in present])
                except sqlite3.Error as exc:
                    db.execute("ROLLBACK TO import_row")
                    failures.append(f"{table}[{index}]: {exc}")
                else:
                    imported[table] += 1
                finally:
                    db.execute("RELEASE import_row")
        db.audit(
            actor,
            "data.import",
            "database",
            None,
            {"imported": imported, "failures": len(failures)},
        )
    result: dict[str, Any] = {"imported": imported, "failures": failures}
    if failures:
        log_event(
            logger,
            logging.WARNING,
            "import.partial",
            f"import partially applied: {len(failures)} row(s) failed",
            actor=actor,
            exit_status=1,
            error_code="partial",
        )
        raise PartialError(
            f"import partially applied: {sum(imported.values())} rows imported,"
            f" {len(failures)} failed: " + "; ".join(failures[:5])
        )
    return result


def read_import(db: Database, actor: str, path: str | Path) -> dict[str, Any]:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise EnvironmentError_(f"cannot read import {path}: {exc}") from exc
    try:
        snapshot = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"import file is not valid JSON: {exc}") from exc
    if not isinstance(snapshot, dict):
        raise ValidationError("import file must contain a JSON object")
    return import_snapshot(db, actor, snapshot)


def backup_database(db: Database, path: str | Path) -> Path:
    """Copy the database file (0600). Refuses to overwrite an existing file."""
    target = Path(path)
    if target.exists():
        raise EnvironmentError_(f"backup target already exists: {path}")
    if str(db.path) == ":memory:":
        raise EnvironmentError_("an in-memory database cannot be backed up")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    try:
        shutil.copyfile(db.path, target)
        os.chmod(target, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write backup {path}: {exc}") from exc
    return target


def restore_database(backup: str | Path, target: str | Path) -> Path:
    """Restore a backup over ``target`` after verifying it opens cleanly."""
    source = Path(backup)
    destination = Path(target)
    if not source.exists():
        raise EnvironmentError_(f"backup not found: {backup}")
    probe = Database(source)
    try:
        try:
            integrity = probe.query_one("PRAGMA integrity_check")
        except sqlite3.Error as exc:
            raise EnvironmentError_(f"backup {backup} is not a readable database: {exc}") from exc
        if not integrity or next(iter(integrity.values())) != "ok":
            raise EnvironmentError_(f"backup {backup} fails its integrity check")
        probe.migrate()
    finally:
        probe.close()
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        os.chmod(destination, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot restore to {target}: {exc}") from exc
    return destination
