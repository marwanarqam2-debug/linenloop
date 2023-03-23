"""Backup retention, freshness and bulk verification.

Retention keeps the newest backup per day for a daily window plus
the newest per ISO week for a weekly window, and always the newest
overall; applying a plan deletes only registry-recorded paths and
only with explicit confirmation. Freshness answers the one question
the doctor asks every day: how old is the newest backup we could
actually restore from?
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from linenloop import validation as v
from linenloop.backup_drills import get_backup, list_backups, verify_backup
from linenloop.db import Database, mutation, require_actor
from linenloop.errors import EnvironmentError_, ValidationError
from linenloop.resilience_common import parse_moment, user_tables


def retention_plan(db: Database, keep_daily: int = 7, keep_weekly: int = 4) -> dict[str, Any]:
    """Which backups retention would prune, without touching anything.

    Keeps the newest backup of each of the most recent ``keep_daily``
    days that have one, plus the newest of each of the most recent
    ``keep_weekly`` ISO weeks; the single newest backup overall is
    always kept, whatever the numbers say. Everything else live is a
    candidate. Planning and applying are separate calls so a plan can
    be eyeballed (or diffed in a runbook) before files disappear.
    """
    v.require_int(keep_daily, "keep daily", 0, 3650)
    v.require_int(keep_weekly, "keep weekly", 0, 520)
    rows = db.query(
        "SELECT code, kind, path, created_at, size_bytes, status FROM backup_records"
        " WHERE status != 'pruned' ORDER BY created_at DESC, id DESC"
    )
    keep: set[str] = set()
    if rows:
        keep.add(str(rows[0]["code"]))
    seen_days: list[str] = []
    seen_weeks: list[tuple[int, int]] = []
    for row in rows:
        moment = parse_moment(str(row["created_at"]), "created at")
        day = moment.date().isoformat()
        iso = moment.date().isocalendar()
        week = (iso[0], iso[1])
        if day not in seen_days:
            seen_days.append(day)
            if len(seen_days) <= keep_daily:
                keep.add(str(row["code"]))
        if week not in seen_weeks:
            seen_weeks.append(week)
            if len(seen_weeks) <= keep_weekly:
                keep.add(str(row["code"]))
    candidates = [row for row in rows if str(row["code"]) not in keep]
    return {
        "keep_daily": keep_daily,
        "keep_weekly": keep_weekly,
        "keep": sorted(keep),
        "candidates": candidates,
        "candidate_bytes": sum(int(row["size_bytes"]) for row in candidates),
    }


@mutation
def apply_retention(
    db: Database, actor: str, codes: list[str], confirm: bool = False
) -> dict[str, Any]:
    """Delete candidate backup files and mark them pruned.

    Refuses without ``confirm=True`` -- the explicit flag is the whole
    point -- and only ever deletes paths recorded in the registry.
    A file already gone still prunes cleanly (the goal state holds);
    the record stays, marked pruned, as the audit trail.
    """
    actor = require_actor(actor)
    if not confirm:
        raise ValidationError("retention apply needs the explicit confirm flag")
    if not codes:
        raise ValidationError("retention apply needs at least one backup code")
    pruned: list[str] = []
    freed = 0
    for code in codes:
        record = get_backup(db, code)
        if str(record["status"]) == "pruned":
            continue
        path = Path(str(record["path"]))
        if path.is_file():
            freed += path.stat().st_size
            try:
                path.unlink()
            except OSError as exc:
                raise EnvironmentError_(f"cannot delete backup {path}: {exc}") from exc
        db.execute("UPDATE backup_records SET status = 'pruned' WHERE code = ?", (code,))
        db.audit(actor, "backup.prune", "backup_record", int(record["id"]), {"code": code})
        pruned.append(code)
    return {"pruned": pruned, "freed_bytes": freed}


def backup_freshness(
    db: Database, max_age_days: int = 2, as_of: str | None = None
) -> dict[str, Any]:
    """Age of the newest live backup, for doctor/CLI freshness checks."""
    v.require_int(max_age_days, "max age days", 0, 3650)
    moment = parse_moment(as_of, "as of") if as_of else datetime.now(timezone.utc)
    row = db.query_one(
        "SELECT code, created_at, status FROM backup_records WHERE status != 'pruned'"
        " ORDER BY created_at DESC, id DESC LIMIT 1"
    )
    if row is None:
        return {
            "latest_code": "",
            "latest_at": "",
            "age_days": None,
            "max_age_days": max_age_days,
            "stale": True,
            "tables": len(user_tables(db)),
        }
    age = (moment - parse_moment(str(row["created_at"]), "created at")).days
    return {
        "latest_code": row["code"],
        "latest_at": row["created_at"],
        "age_days": age,
        "max_age_days": max_age_days,
        "stale": age > max_age_days,
        "tables": len(user_tables(db)),
    }


def verify_all(db: Database, actor: str, kind: str | None = None) -> dict[str, Any]:
    """Verify every live registered backup; report all failures at once.

    A sweep that stops at the first bad backup leaves the operator
    guessing about the rest, so each record is verified independently
    and the summary counts both outcomes.
    """
    actor = require_actor(actor)
    rows = list_backups(db, kind=kind, limit=10000)
    results: list[dict[str, Any]] = []
    for row in rows:
        if str(row["status"]) == "pruned":
            continue
        results.append(verify_backup(db, actor, str(row["code"])))
    failed = [str(result["code"]) for result in results if not result["ok"]]
    return {
        "checked": len(results),
        "passed": len(results) - len(failed),
        "failed": failed,
        "results": results,
        "ok": not failed,
    }
