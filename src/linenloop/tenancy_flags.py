"""Feature flags: master switch, rollout percentage, tenant overrides.

Evaluation order is fixed and reported with its reason, because "why
is this tenant seeing the new flow?" must be answerable from the
answer itself:

1. a retired flag is off for everyone;
2. a tenant override (``on``/``off``) wins over everything else;
3. with the master switch off, the flag is off;
4. otherwise the rollout percentage decides, by a deterministic hash
   bucket of flag, tenant and subject -- the same subject always
   lands in the same bucket, so raising the percentage only ever adds
   subjects, never flips one back off.
"""

from __future__ import annotations

import hashlib
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
)
from linenloop.tenancy import get_tenant, require_active_tenant

FLAG_STATUSES = ("active", "retired")
OVERRIDE_STATES = ("on", "off")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    # Retired is terminal: reviving a flag code would silently change
    # what its recorded history meant. A returning feature is a new flag.
    "retired": (),
}


@mutation
def add_flag(
    db: Database,
    actor: str,
    code: str,
    name: str,
    description: str = "",
    base_enabled: bool = False,
    rollout_percent: int = 0,
) -> Row:
    """Declare a flag. New flags start off unless told otherwise."""
    code = v.require_code(code, "flag code")
    v.require_int(rollout_percent, "rollout percent", 0, 100)
    ensure_new_code(db, "feature_flags", code, "feature flag")
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO feature_flags (code, name, description, base_enabled,"
        " rollout_percent, status, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.optional_text(description, "description"),
            1 if base_enabled else 0,
            rollout_percent,
            now,
            now,
        ),
    )
    flag_id = int(cursor.lastrowid or 0)
    _record_history(
        db,
        actor,
        flag_id,
        0,
        "create",
        None,
        f"base={'on' if base_enabled else 'off'} rollout={rollout_percent}",
        "",
    )
    db.audit(actor, "flag.add", "feature_flag", flag_id, {"code": code})
    return get_flag(db, code)


def get_flag(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT * FROM feature_flags WHERE code = ?",
        code,
        "feature flag",
        "flag code",
    )


def list_flags(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if status is not None:
        filters.append(("status", v.require_choice(status, FLAG_STATUSES, "status")))
    return list_coded(db, "feature_flags", limit, *filters)


@mutation
def update_flag(
    db: Database,
    actor: str,
    code: str,
    base_enabled: bool | None = None,
    rollout_percent: int | None = None,
    reason: str = "",
) -> Row:
    """Change the master switch and/or rollout, with history."""
    flag = get_flag(db, code)
    if flag["status"] == "retired":
        raise StateError(f"feature flag {code} is retired")
    if base_enabled is None and rollout_percent is None:
        raise StateError("nothing to update: pass --enabled/--disabled or --rollout")
    if rollout_percent is not None:
        v.require_int(rollout_percent, "rollout percent", 0, 100)
    old = f"base={'on' if flag['base_enabled'] else 'off'} rollout={flag['rollout_percent']}"
    new_base = bool(flag["base_enabled"]) if base_enabled is None else base_enabled
    new_rollout = int(flag["rollout_percent"]) if rollout_percent is None else rollout_percent
    db.execute(
        "UPDATE feature_flags SET base_enabled = ?, rollout_percent = ?, updated_at = ?"
        " WHERE id = ?",
        (1 if new_base else 0, new_rollout, utc_now(), flag["id"]),
    )
    new = f"base={'on' if new_base else 'off'} rollout={new_rollout}"
    _record_history(db, actor, int(flag["id"]), 0, "update", old, new, reason)
    db.audit(
        actor,
        "flag.update",
        "feature_flag",
        int(flag["id"]),
        {"code": code, "new": new},
    )
    return get_flag(db, code)


@mutation
def retire_flag(db: Database, actor: str, code: str, reason: str = "") -> Row:
    """Retire a flag: off for everyone, overrides kept for the record."""
    flag = get_flag(db, code)
    check_transition(str(flag["status"]), "retired", _TRANSITIONS, "feature flag", code)
    db.execute(
        "UPDATE feature_flags SET status = 'retired', updated_at = ? WHERE id = ?",
        (utc_now(), flag["id"]),
    )
    _record_history(db, actor, int(flag["id"]), 0, "retire", "active", "retired", reason)
    db.audit(actor, "flag.retire", "feature_flag", int(flag["id"]), {"code": code})
    return get_flag(db, code)


@mutation
def set_flag_override(
    db: Database, actor: str, code: str, tenant_code: str, state: str, reason: str = ""
) -> dict[str, Any]:
    """Pin a flag on or off for one tenant, whatever the rollout says."""
    flag = get_flag(db, code)
    if flag["status"] == "retired":
        raise StateError(f"feature flag {code} is retired")
    tenant = require_active_tenant(db, tenant_code)
    state = v.require_choice(state, OVERRIDE_STATES, "override state")
    existing = db.query_one(
        "SELECT * FROM tenant_flag_overrides WHERE flag_id = ? AND tenant_id = ?",
        (flag["id"], tenant["id"]),
    )
    old = str(existing["state"]) if existing else None
    if existing:
        db.execute(
            "UPDATE tenant_flag_overrides SET state = ?, updated_by = ?, updated_at = ?"
            " WHERE id = ?",
            (state, actor, utc_now(), existing["id"]),
        )
    else:
        db.execute(
            "INSERT INTO tenant_flag_overrides (flag_id, tenant_id, state, updated_by,"
            " updated_at) VALUES (?, ?, ?, ?, ?)",
            (flag["id"], tenant["id"], state, actor, utc_now()),
        )
    _record_history(db, actor, int(flag["id"]), int(tenant["id"]), "override", old, state, reason)
    db.audit(
        actor,
        "flag.override",
        "feature_flag",
        int(flag["id"]),
        {"code": code, "tenant": tenant_code, "state": state},
    )
    return evaluate_flag(db, code, tenant_code)


@mutation
def clear_flag_override(
    db: Database, actor: str, code: str, tenant_code: str, reason: str = ""
) -> dict[str, Any]:
    """Remove a tenant pin so the flag follows switch and rollout again."""
    flag = get_flag(db, code)
    tenant = get_tenant(db, tenant_code)
    existing = db.query_one(
        "SELECT * FROM tenant_flag_overrides WHERE flag_id = ? AND tenant_id = ?",
        (flag["id"], tenant["id"]),
    )
    if existing is None:
        raise NotFoundError(f"flag {code} has no override for tenant {tenant_code}")
    db.execute("DELETE FROM tenant_flag_overrides WHERE id = ?", (existing["id"],))
    _record_history(
        db,
        actor,
        int(flag["id"]),
        int(tenant["id"]),
        "clear-override",
        str(existing["state"]),
        None,
        reason,
    )
    db.audit(
        actor,
        "flag.clear_override",
        "feature_flag",
        int(flag["id"]),
        {"code": code, "tenant": tenant_code},
    )
    return evaluate_flag(db, code, tenant_code)


def rollout_bucket(flag_code: str, tenant_code: str, subject: str) -> int:
    """Deterministic bucket 0-99 for a subject.

    SHA-256 of the three names, not Python's salted ``hash``: the
    bucket must be identical across processes and restarts, or a
    rollout would reshuffle its audience on every deploy.
    """
    digest = hashlib.sha256(f"{flag_code}\x00{tenant_code}\x00{subject}".encode()).hexdigest()
    return int(digest[:8], 16) % 100


def evaluate_flag(
    db: Database, code: str, tenant_code: str | None = None, subject: str = ""
) -> dict[str, Any]:
    """Evaluate a flag for a tenant/subject, with the reason spelled out."""
    flag = get_flag(db, code)
    tenant_id = 0
    if tenant_code is not None:
        tenant_id = int(get_tenant(db, tenant_code)["id"])
    effective_subject = subject.strip() or (tenant_code or "global")
    bucket = rollout_bucket(code, tenant_code or "", effective_subject)
    result: dict[str, Any] = {
        "flag": code,
        "tenant_code": tenant_code or "",
        "subject": effective_subject,
        "bucket": bucket,
        "rollout_percent": int(flag["rollout_percent"]),
        "base_enabled": bool(flag["base_enabled"]),
        "status": flag["status"],
        "enabled": False,
        "reason": "",
    }
    if flag["status"] == "retired":
        result["reason"] = "retired"
        return result
    if tenant_id:
        override = db.query_one(
            "SELECT state FROM tenant_flag_overrides WHERE flag_id = ? AND tenant_id = ?",
            (flag["id"], tenant_id),
        )
        if override is not None:
            result["enabled"] = str(override["state"]) == "on"
            result["reason"] = f"tenant override {override['state']}"
            return result
    if not flag["base_enabled"]:
        result["reason"] = "master switch off"
        return result
    if bucket < int(flag["rollout_percent"]):
        result["enabled"] = True
        result["reason"] = "inside rollout"
    else:
        result["reason"] = "outside rollout"
    return result


def _record_history(
    db: Database,
    actor: str,
    flag_id: int,
    tenant_id: int,
    action: str,
    old: str | None,
    new: str | None,
    reason: str,
) -> None:
    db.execute(
        "INSERT INTO tenant_flag_history (flag_id, tenant_id, action, old_value, new_value,"
        " actor, reason, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            flag_id,
            tenant_id,
            action,
            old,
            new,
            actor,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
