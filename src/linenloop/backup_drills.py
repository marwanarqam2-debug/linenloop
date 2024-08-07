"""Backup registry, verification and restore drills.

Registering a backup pins the file's hash, size, schema version and
per-table row counts into ``backup_records``; verification re-opens
the file read-only and compares all of it, so a truncated copy, a
bit-rotted file or a backup taken from a different database is caught
before it is needed. A drill goes one step further and actually
restores into a throwaway target, because a backup that verifies but
does not restore is only a more expensive hope.

Verification and drills record their outcome and return it instead of
raising: a failed check is the answer, not an exception, and the CLI
turns it into exit status 1. Only unusable input (unknown code,
missing file at registration, duplicate code) raises.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.portability import import_snapshot, restore_database
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded
from linenloop.resilience_common import (
    dump_json,
    load_json_object,
    parse_moment,
    require_existing_file,
    sha256_file,
    table_counts,
)

KINDS = ("backup", "export")
STATUSES = ("registered", "verified", "failed", "pruned")


def _open_readonly(path: Path) -> sqlite3.Connection:
    """Open a backup file read-only: verification must never mutate it.

    ``mode=ro`` also stops SQLite creating ``-wal``/``-shm`` sidecars
    next to a backup an operator may have mounted read-only.
    """
    uri = f"file:{quote(str(path))}?mode=ro"
    try:
        conn = sqlite3.connect(uri, uri=True)
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"cannot open backup {path}: {exc}") from exc
    conn.row_factory = sqlite3.Row
    return conn


def _inspect_backup_file(path: Path) -> dict[str, Any]:
    """Integrity, FK, schema version and counts of a backup file."""
    conn = _open_readonly(path)
    try:
        integrity_row = conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(integrity_row[0]) if integrity_row else "no result"
        fk_violations = len(conn.execute("PRAGMA foreign_key_check").fetchall())
        has_version = conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'schema_version'"
        ).fetchone()
        version = 0
        if has_version:
            row = conn.execute("SELECT version FROM schema_version").fetchone()
            version = int(row[0]) if row else 0
        tables = [
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
                " AND name NOT LIKE 'sqlite_%' AND name != 'schema_version' ORDER BY name"
            ).fetchall()
        ]
        counts = {
            name: int(conn.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0])  # noqa: S608
            for name in tables
        }
    except sqlite3.Error as exc:
        raise EnvironmentError_(f"backup {path} is not a readable database: {exc}") from exc
    finally:
        conn.close()
    return {
        "integrity": integrity,
        "foreign_key_violations": fk_violations,
        "schema_version": version,
        "table_counts": counts,
    }


def _inspect_export_file(path: Path) -> dict[str, Any]:
    """Format, version and counts of an export snapshot file."""
    try:
        snapshot = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EnvironmentError_(f"cannot read export {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"export {path} is not valid JSON: {exc}") from exc
    if not isinstance(snapshot, dict) or snapshot.get("format") != "linenloop-export":
        raise ValidationError(f"export {path} is not a linenloop export file")
    counts = {
        str(name): len(rows)
        for name, rows in snapshot.items()
        if name not in {"format", "version"} and isinstance(rows, list)
    }
    version = snapshot.get("version")
    return {
        "integrity": "ok",
        "foreign_key_violations": 0,
        "schema_version": int(version) if isinstance(version, int) else 0,
        "table_counts": counts,
    }


def _inspect(kind: str, path: Path) -> dict[str, Any]:
    return _inspect_backup_file(path) if kind == "backup" else _inspect_export_file(path)


@mutation
def register_backup(
    db: Database, actor: str, code: str, kind: str, path: str, created_at: str | None = None
) -> Row:
    """Register an existing backup/export file with its fingerprint.

    The file is hashed and inspected now, while the operator still
    knows where it came from; ``created_at`` defaults to registration
    time but may name when the backup was actually taken, which is
    what retention and freshness judge.
    """
    code = v.require_code(code)
    kind = v.require_choice(kind, KINDS, "backup kind")
    target = require_existing_file(path, "backup path")
    ensure_new_code(db, "backup_records", code, "backup")
    taken = utc_now()
    if created_at:
        taken = parse_moment(created_at, "created at").isoformat(timespec="seconds")
    inspected = _inspect(kind, target)
    if inspected["integrity"] != "ok":
        raise EnvironmentError_(f"backup {path} fails its integrity check; not registering it")
    cursor = db.execute(
        "INSERT INTO backup_records (code, kind, path, created_at, actor, size_bytes,"
        " sha256, schema_version, table_counts, status)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'registered')",
        (
            code,
            kind,
            str(target),
            taken,
            actor,
            target.stat().st_size,
            sha256_file(target),
            int(inspected["schema_version"]),
            dump_json(inspected["table_counts"]),
        ),
    )
    db.audit(
        actor,
        "backup.register",
        "backup_record",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "path": str(target)},
    )
    return get_backup(db, code)


def get_backup(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM backup_records WHERE code = ?", code, "backup")


def list_backups(
    db: Database, kind: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if kind is not None:
        filters.append(("kind", v.require_choice(kind, KINDS, "backup kind")))
    if status is not None:
        filters.append(("status", v.require_choice(status, STATUSES, "backup status")))
    return list_coded(db, "backup_records", limit, *filters)


def _count_drift(recorded: dict[str, Any], actual: dict[str, int]) -> list[dict[str, Any]]:
    drift: list[dict[str, Any]] = []
    for name in sorted(set(recorded) | set(actual)):
        before = recorded.get(name)
        after = actual.get(name)
        if before != after:
            drift.append({"table": name, "recorded": before, "actual": after})
    return drift


@mutation
def verify_backup(db: Database, actor: str, code: str) -> dict[str, Any]:
    """Re-check a registered file against its fingerprint.

    Returns the check breakdown and stamps the record verified/failed;
    a mismatch is reported, not raised, so a sweep over every backup
    finishes and lists all the bad ones.
    """
    record = get_backup(db, code)
    checks: dict[str, Any] = {"code": code, "kind": record["kind"], "path": record["path"]}
    path = Path(str(record["path"]))
    if str(record["status"]) == "pruned":
        checks.update(ok=False, error="backup was pruned by retention")
        return checks
    if not path.is_file():
        checks.update(ok=False, error="backup file is missing")
        _stamp(db, actor, record, "failed", checks)
        return checks
    checks["size_bytes"] = path.stat().st_size
    checks["size_matches"] = checks["size_bytes"] == int(record["size_bytes"])
    checks["sha256_matches"] = sha256_file(path) == str(record["sha256"])
    try:
        inspected = _inspect(str(record["kind"]), path)
    except (EnvironmentError_, ValidationError) as exc:
        checks.update(ok=False, error=exc.message)
        _stamp(db, actor, record, "failed", checks)
        return checks
    checks["integrity"] = inspected["integrity"]
    checks["foreign_key_violations"] = inspected["foreign_key_violations"]
    checks["schema_version"] = inspected["schema_version"]
    checks["schema_matches"] = inspected["schema_version"] == int(record["schema_version"])
    recorded = load_json_object(str(record["table_counts"]), "table counts")
    checks["count_drift"] = _count_drift(recorded, inspected["table_counts"])
    checks["ok"] = bool(
        checks["size_matches"]
        and checks["sha256_matches"]
        and checks["integrity"] == "ok"
        and checks["foreign_key_violations"] == 0
        and checks["schema_matches"]
        and not checks["count_drift"]
    )
    _stamp(db, actor, record, "verified" if checks["ok"] else "failed", checks)
    return checks


def _stamp(db: Database, actor: str, record: Row, status: str, checks: dict[str, Any]) -> None:
    db.execute("UPDATE backup_records SET status = ? WHERE code = ?", (status, record["code"]))
    db.audit(
        actor,
        "backup.verify",
        "backup_record",
        int(record["id"]),
        {"code": record["code"], "status": status, "ok": bool(checks.get("ok"))},
    )


@mutation
def run_drill(
    db: Database, actor: str, code: str, backup_code: str, work_dir: str | None = None
) -> Row:
    """Restore a registered backup into a throwaway target and check it.

    The drill target is a temporary directory removed afterwards; the
    recorded checks say which stage failed (verify, restore,
    integrity, foreign keys, counts, health) rather than a bare fail.
    """
    code = v.require_code(code)
    record = get_backup(db, backup_code)
    ensure_new_code(db, "drill_runs", code, "drill")
    started = time.perf_counter()
    checks: dict[str, Any] = {}
    result = "pass"
    try:
        verified = verify_backup(db, actor, backup_code)
        checks["verify_ok"] = bool(verified.get("ok"))
        if not checks["verify_ok"]:
            result = "fail"
        else:
            checks.update(_drill_restore(db, actor, record, work_dir))
            if not all(
                checks.get(name)
                for name in ("restored", "integrity_ok", "foreign_keys_ok", "counts_match")
            ):
                result = "fail"
    except (EnvironmentError_, ValidationError, PartialError) as exc:
        checks["error"] = exc.message
        result = "fail"
    duration_ms = int((time.perf_counter() - started) * 1000)
    insert_coded(
        db,
        actor,
        "drill_runs",
        "drill_run",
        {
            "code": code,
            "backup_code": backup_code,
            "ran_at": utc_now(),
            "actor": actor,
            "result": result,
            "checks": dump_json(checks),
            "duration_ms": duration_ms,
        },
        {"code": code, "backup_code": backup_code, "result": result},
        action="backup.drill",
    )
    return get_drill(db, code)


def _drill_restore(
    db: Database, actor: str, record: Row, work_dir: str | None = None
) -> dict[str, Any]:
    """Restore into a temp target; compare against the recorded counts."""
    source = Path(str(record["path"]))
    recorded = load_json_object(str(record["table_counts"]), "table counts")
    # work_dir lets an operator drill on the backup volume itself
    # (same filesystem, known free space) instead of the system temp.
    with tempfile.TemporaryDirectory(prefix="linenloop-drill-", dir=work_dir) as tmp:
        target = Path(tmp) / "drill.db"
        if record["kind"] == "backup":
            restore_database(source, target)
        else:
            snapshot = json.loads(source.read_text(encoding="utf-8"))
            fresh = Database(target)
            try:
                fresh.migrate()
                import_snapshot(fresh, actor, snapshot)
            finally:
                fresh.close()
        probe = Database(target)
        try:
            probe.migrate()
            integrity_row = probe.query_one("PRAGMA integrity_check")
            integrity = str(next(iter(integrity_row.values()))) if integrity_row else "no result"
            violations = probe.query("PRAGMA foreign_key_check")
            counts = table_counts(probe)
            # A backup taken before later migrations gains empty tables
            # on restore; only recorded tables must match exactly.
            # Importing an export audits itself into the restored
            # database, so its audit_log legitimately grows by one.
            expected = dict(recorded)
            if record["kind"] == "export" and "audit_log" in expected:
                expected["audit_log"] = int(expected["audit_log"]) + 1
            drift = [
                {"table": name, "recorded": recorded[name], "actual": counts.get(name)}
                for name in sorted(expected)
                if counts.get(name) != expected[name]
            ]
            return {
                "restored": True,
                "integrity_ok": integrity == "ok",
                "foreign_keys_ok": not violations,
                "counts_match": not drift,
                "count_drift": drift,
                "tables_restored": len(counts),
                "rows_restored": sum(counts.values()),
            }
        finally:
            probe.close()


def get_drill(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM drill_runs WHERE code = ?", code, "drill")


def list_drills(db: Database, backup_code: str | None = None, limit: int = 500) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if backup_code is not None:
        filters.append(("backup_code", v.require_code(backup_code, "backup code")))
    return list_coded(db, "drill_runs", limit, *filters)


def drill_status(db: Database, max_age_days: int = 30, as_of: str | None = None) -> dict[str, Any]:
    """Age of the last successful drill; overdue past ``max_age_days``."""
    v.require_int(max_age_days, "max age days", 0, 3650)
    moment = parse_moment(as_of, "as of") if as_of else datetime.now(timezone.utc)
    row = db.query_one(
        "SELECT code, backup_code, ran_at FROM drill_runs WHERE result = 'pass'"
        " ORDER BY ran_at DESC, id DESC LIMIT 1"
    )
    latest_backup = db.query_one(
        "SELECT code, created_at FROM backup_records WHERE status != 'pruned'"
        " ORDER BY created_at DESC, id DESC LIMIT 1"
    )
    result: dict[str, Any] = {
        "max_age_days": max_age_days,
        "as_of": moment.isoformat(timespec="seconds"),
        "latest_backup_code": latest_backup["code"] if latest_backup else "",
        "latest_backup_at": latest_backup["created_at"] if latest_backup else "",
        "last_successful_drill": row["code"] if row else "",
        "last_successful_backup": row["backup_code"] if row else "",
        "last_successful_at": row["ran_at"] if row else "",
        "age_days": None,
        "overdue": True,
    }
    if row:
        age = (moment - parse_moment(str(row["ran_at"]), "ran at")).days
        result["age_days"] = age
        result["overdue"] = age > max_age_days
    return result
