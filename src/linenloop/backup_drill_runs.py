"""Backup restore drills: rehearsed recovery against registered backups."""

from __future__ import annotations

import json
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.backup_drills import get_backup, verify_backup
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.portability import import_snapshot, restore_database
from linenloop.records import ensure_new_code, fetch_by_code, insert_coded, list_coded
from linenloop.resilience_common import (
    dump_json,
    load_json_object,
    parse_moment,
    table_counts,
)

KINDS = ("backup", "export")
STATUSES = ("registered", "verified", "failed", "pruned")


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
