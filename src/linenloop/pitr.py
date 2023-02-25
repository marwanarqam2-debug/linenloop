"""Point-in-time restore planning, honestly scoped.

There is no write-ahead archive to replay here, and the audit log is
not one either: audit ``detail`` carries the handful of fields each
mutation chose to record (usually a code and a status), not full row
images, so most entries cannot be re-applied mechanically. Pretending
otherwise would produce a restore that silently diverges.

What this module does instead:

* a snapshot manifest pins an export's format, version, table counts
  and a SHA-256 over its canonical JSON, so the snapshot being
  restored is provably the snapshot that was taken;
* ``build_restore_plan`` lists, grouped by entity and action, the
  audit entries between the snapshot and a target moment, classifying
  each as a replayable candidate (a create/update whose detail names
  the record, re-appliable through its domain function by an
  operator) or manual (deletes, imports, detail too thin to act on);
* ``restore_to`` imports a snapshot into a fresh database and
  verifies counts and foreign keys before calling it restored.

The plan is the deliverable an operator works through after the
restore; the classification tells them where to start.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, require_actor, utc_now
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.export_spec import EXPORT_FORMAT, EXPORT_VERSION, TABLES
from linenloop.portability import import_snapshot
from linenloop.resilience_common import (
    load_json_object,
    parse_moment,
    require_existing_file,
    sha256_json,
    table_counts,
)

# Action fragments whose audit detail names a record well enough that
# an operator can re-apply the change through its domain function.
_REPLAYABLE_HINTS = ("create", "add", "update", "set", "register", "record", "generate")
_MANUAL_HINTS = ("delete", "remove", "import", "prune", "restore", "purge")


def snapshot_counts(snapshot: dict[str, Any]) -> dict[str, int]:
    """Row counts per table in a snapshot dict, validating its shape."""
    if snapshot.get("format") != EXPORT_FORMAT:
        raise ValidationError("not a linenloop export snapshot")
    counts: dict[str, int] = {}
    for name, rows in snapshot.items():
        if name in {"format", "version"}:
            continue
        if name not in TABLES:
            raise ValidationError(f"unknown table in snapshot: {name}")
        if not isinstance(rows, list):
            raise ValidationError(f"snapshot table {name} must be a list of rows")
        counts[name] = len(rows)
    return counts


def snapshot_manifest(snapshot: dict[str, Any], exported_at: str | None = None) -> dict[str, Any]:
    """Manifest pinning a snapshot: counts plus a canonical-JSON hash.

    ``exported_at`` defaults to the newest audit timestamp inside the
    snapshot -- the last moment the snapshot provably contains -- and
    to now for an empty database. An explicit value (recorded when
    the export was written) is better and always wins.
    """
    counts = snapshot_counts(snapshot)
    version = snapshot.get("version")
    if not isinstance(version, int) or not 1 <= version <= EXPORT_VERSION:
        raise ValidationError(f"unsupported export version: {version!r}")
    moment = exported_at or _snapshot_moment(snapshot) or utc_now()
    parse_moment(moment, "exported at")
    return {
        "format": EXPORT_FORMAT,
        "version": version,
        "exported_at": moment,
        "table_counts": counts,
        "total_rows": sum(counts.values()),
        "tables": len(counts),
        "sha256": sha256_json(snapshot),
    }


def _snapshot_moment(snapshot: dict[str, Any]) -> str | None:
    rows = snapshot.get("audit_log")
    if not isinstance(rows, list) or not rows:
        return None
    stamps = [
        str(row["created_at"]) for row in rows if isinstance(row, dict) and row.get("created_at")
    ]
    return max(stamps) if stamps else None


def verify_manifest(snapshot: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    """Compare a snapshot against its manifest; report, do not raise."""
    checks: dict[str, Any] = {"ok": False}
    try:
        actual = snapshot_manifest(snapshot, exported_at=str(manifest.get("exported_at") or ""))
    except ValidationError as exc:
        checks["error"] = exc.message
        return checks
    checks["format_matches"] = manifest.get("format") == actual["format"]
    checks["version_matches"] = manifest.get("version") == actual["version"]
    checks["sha256_matches"] = manifest.get("sha256") == actual["sha256"]
    recorded = manifest.get("table_counts")
    checks["counts_match"] = recorded == actual["table_counts"]
    if isinstance(recorded, dict):
        checks["count_drift"] = [
            {
                "table": name,
                "recorded": recorded.get(name),
                "actual": actual["table_counts"].get(name),
            }
            for name in sorted(set(recorded) | set(actual["table_counts"]))
            if recorded.get(name) != actual["table_counts"].get(name)
        ]
    checks["total_rows"] = actual["total_rows"]
    checks["ok"] = bool(
        checks["format_matches"]
        and checks["version_matches"]
        and checks["sha256_matches"]
        and checks["counts_match"]
    )
    return checks


def read_snapshot_file(path: str) -> dict[str, Any]:
    """Load and shape-check an export snapshot from a file."""
    target = require_existing_file(path, "snapshot path")
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except OSError as exc:
        raise EnvironmentError_(f"cannot read snapshot {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"snapshot {path} is not valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValidationError("snapshot file must contain a JSON object")
    snapshot_counts(parsed)
    return parsed


def classify_entry(action: str, detail: dict[str, Any]) -> str:
    """``replayable`` candidate or ``manual`` for one audit entry.

    Replayable means the detail names the record (a code) and the
    action is a create/update an operator can re-issue through its
    domain function. Everything else -- deletes, imports, entries
    whose detail is empty -- needs a human decision, because the
    audit row alone does not carry the data to redo it.
    """
    lowered = action.lower()
    if any(hint in lowered for hint in _MANUAL_HINTS):
        return "manual"
    if not detail:
        return "manual"
    if "code" not in detail and "entity_code" not in detail:
        return "manual"
    if any(hint in lowered for hint in _REPLAYABLE_HINTS):
        return "replayable"
    return "manual"


def build_restore_plan(
    db: Database,
    snapshot: dict[str, Any],
    as_of: str,
    snapshot_at: str | None = None,
    limit: int = 1000,
) -> dict[str, Any]:
    """Audit work between a snapshot and ``as_of``, grouped for replay.

    ``snapshot_at`` is when the snapshot was taken; without it the
    newest audit timestamp inside the snapshot is used, which is
    conservative (entries the snapshot already contains are not
    listed). Entries after ``as_of`` are excluded: restoring to a
    moment means not re-applying what came after it either.
    """
    v.require_int(limit, "limit", 1, 100000)
    counts = snapshot_counts(snapshot)
    start_text = snapshot_at or _snapshot_moment(snapshot)
    if not start_text:
        raise ValidationError("snapshot carries no audit timestamps; pass snapshot_at explicitly")
    start = parse_moment(start_text, "snapshot at")
    end = parse_moment(as_of, "as of")
    if end < start:
        raise ValidationError("as of must not be before the snapshot moment")
    rows = db.query(
        "SELECT id, actor, action, entity, entity_id, detail, created_at FROM audit_log"
        " WHERE created_at > ? AND created_at <= ? ORDER BY id LIMIT ?",
        (start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"), limit + 1),
    )
    truncated = len(rows) > limit
    rows = rows[:limit]
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    entries: list[dict[str, Any]] = []
    replayable = 0
    for row in rows:
        detail = load_json_object(str(row["detail"] or "{}"), "audit detail")
        classification = classify_entry(str(row["action"]), detail)
        replayable += classification == "replayable"
        key = (str(row["entity"]), str(row["action"]))
        group = groups.setdefault(
            key,
            {
                "entity": key[0],
                "action": key[1],
                "entries": 0,
                "replayable": 0,
                "manual": 0,
                "first_at": row["created_at"],
                "last_at": row["created_at"],
            },
        )
        group["entries"] += 1
        group[classification] += 1
        group["last_at"] = row["created_at"]
        entries.append(
            {
                "id": row["id"],
                "actor": row["actor"],
                "action": row["action"],
                "entity": row["entity"],
                "entity_id": row["entity_id"],
                "code": detail.get("code", ""),
                "classification": classification,
                "created_at": row["created_at"],
            }
        )
    return {
        "snapshot_at": start.isoformat(timespec="seconds"),
        "as_of": end.isoformat(timespec="seconds"),
        "snapshot_tables": len(counts),
        "snapshot_rows": sum(counts.values()),
        "entries": entries,
        "groups": [groups[key] for key in sorted(groups)],
        "total_entries": len(entries),
        "replayable": replayable,
        "manual": len(entries) - replayable,
        "truncated": truncated,
        "note": (
            "audit detail is not a row image: replayable entries are "
            "candidates to re-issue through their domain function, "
            "manual entries need operator judgement"
        ),
    }


def restore_to(
    target_path: str,
    snapshot: dict[str, Any],
    actor: str,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Import ``snapshot`` into a fresh database at ``target_path``.

    Refuses an existing target unless ``overwrite`` is explicit, and
    removes the partial target on failure: a half-restored database
    that looks complete is worse than none. Counts and foreign keys
    are verified against the snapshot before success is reported.
    """
    actor = require_actor(actor)
    counts = snapshot_counts(snapshot)
    target = Path(v.require_text(target_path, "target path", max_length=1000)).expanduser()
    if str(target) == ":memory:":
        raise ValidationError("restore target must be a file path")
    if target.exists() and not overwrite:
        raise EnvironmentError_(
            f"restore target already exists (pass overwrite to replace it): {target_path}"
        )
    if target.exists():
        _remove_database_files(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    db = Database(target)
    try:
        db.migrate()
        imported = import_snapshot(db, actor, snapshot)
        actual = table_counts(db)
        # The import audits itself, so audit_log grows by exactly one.
        expected = dict(counts)
        if "audit_log" in expected:
            expected["audit_log"] += 1
        drift = [
            {"table": name, "expected": expected[name], "actual": actual.get(name)}
            for name in sorted(expected)
            if actual.get(name) != expected[name]
        ]
        violations = db.query("PRAGMA foreign_key_check")
        if drift or violations:
            raise EnvironmentError_(
                f"restored database does not verify: drift={drift} "
                f"foreign_key_violations={len(violations)}"
            )
        result = {
            "target": str(target),
            "imported": imported["imported"],
            "total_rows": sum(counts.values()),
            "tables": len(counts),
            "foreign_key_violations": 0,
            "verified": True,
        }
    except (EnvironmentError_, ValidationError, PartialError):
        db.close()
        _remove_database_files(target)
        raise
    db.close()
    os.chmod(target, 0o600)
    return result


def _remove_database_files(target: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        sidecar = Path(str(target) + suffix)
        if sidecar.exists():
            sidecar.unlink()


def write_manifest(
    snapshot: dict[str, Any], path: str, exported_at: str | None = None
) -> dict[str, Any]:
    """Write a snapshot manifest beside its export; never overwrite.

    The manifest is only useful if it cannot be silently regenerated
    over a tampered snapshot, so an existing file is refused and the
    operator must choose a new name deliberately.
    """
    manifest = snapshot_manifest(snapshot, exported_at)
    target = Path(v.require_text(path, "manifest path", max_length=1000)).expanduser()
    if target.exists():
        raise EnvironmentError_(f"manifest already exists, refusing to overwrite: {path}")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
        os.chmod(target, 0o600)
    except OSError as exc:
        raise EnvironmentError_(f"cannot write manifest {path}: {exc}") from exc
    return {**manifest, "manifest_path": str(target)}
