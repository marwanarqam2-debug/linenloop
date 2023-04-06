"""Typed configuration: declared keys, scoped values, audit history.

Keys are declared in code, not in a table: a setting the software does
not understand is a typo, not configuration, so unknown keys are
refused everywhere. Each declaration carries its type, default,
allowed scopes and bounds, and every stored value is the canonical
text form of a validated typed value.

Resolution is tenant value, then global value, then declared default.
``tenant_id = 0`` is the global scope (see the migration). Every set
and unset writes a history row in the same transaction, so "who
changed this, from what, and why" never depends on the audit log's
retention alone.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError
from linenloop.tenancy_config_keys import (
    CONFIG_KEYS,
    ConfigKey,
    decode_config_value,
    display_config_value,
    get_config_key,
    list_config_keys,
    parse_config_value,
)

__all__ = [
    "CONFIG_KEYS",
    "ConfigKey",
    "decode_config_value",
    "display_config_value",
    "effective_config",
    "effective_config_all",
    "get_config_key",
    "list_config_keys",
    "parse_config_value",
    "set_config_value",
    "unset_config_value",
]
from linenloop.tenancy import get_tenant, require_active_tenant


def _scope_tenant_id(db: Database, spec: ConfigKey, tenant_code: str | None) -> int:
    if tenant_code is None:
        if spec.scope == "tenant":
            raise StateError(f"{spec.key} is tenant-scoped; name a tenant with --tenant")
        return 0
    if spec.scope == "global":
        raise StateError(f"{spec.key} is global-only; it cannot be set per tenant")
    return int(require_active_tenant(db, tenant_code)["id"])


def _stored_value(db: Database, tenant_id: int, key: str) -> Row | None:
    return db.query_one(
        "SELECT * FROM tenant_config_values WHERE tenant_id = ? AND config_key = ?",
        (tenant_id, key),
    )


@mutation
def set_config_value(
    db: Database,
    actor: str,
    key: str,
    value: str,
    tenant_code: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Set a global or tenant value, recording the change in history."""
    spec = get_config_key(key)
    canonical = parse_config_value(spec, value)
    tenant_id = _scope_tenant_id(db, spec, tenant_code)
    existing = _stored_value(db, tenant_id, spec.key)
    old = str(existing["value_text"]) if existing else None
    now = utc_now()
    if existing:
        db.execute(
            "UPDATE tenant_config_values SET value_text = ?, updated_by = ?, updated_at = ?"
            " WHERE id = ?",
            (canonical, actor, now, existing["id"]),
        )
    else:
        db.execute(
            "INSERT INTO tenant_config_values (tenant_id, config_key, value_text,"
            " updated_by, updated_at) VALUES (?, ?, ?, ?, ?)",
            (tenant_id, spec.key, canonical, actor, now),
        )
    _record_history(db, actor, tenant_id, spec.key, "set", old, canonical, reason)
    db.audit(
        actor,
        "tenant_config.set",
        "tenant_config",
        tenant_id or None,
        {"key": spec.key, "tenant": tenant_code or "", "old": old, "new": canonical},
    )
    return effective_config(db, spec.key, tenant_code)


@mutation
def unset_config_value(
    db: Database,
    actor: str,
    key: str,
    tenant_code: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Remove a scoped value so resolution falls through to the next layer."""
    spec = get_config_key(key)
    tenant_id = _scope_tenant_id(db, spec, tenant_code)
    existing = _stored_value(db, tenant_id, spec.key)
    if existing is None:
        scope = f"tenant {tenant_code}" if tenant_code else "the global scope"
        raise NotFoundError(f"{spec.key} is not set for {scope}")
    db.execute("DELETE FROM tenant_config_values WHERE id = ?", (existing["id"],))
    _record_history(
        db,
        actor,
        tenant_id,
        spec.key,
        "unset",
        str(existing["value_text"]),
        None,
        reason,
    )
    db.audit(
        actor,
        "tenant_config.unset",
        "tenant_config",
        tenant_id or None,
        {"key": spec.key, "tenant": tenant_code or "", "old": existing["value_text"]},
    )
    return effective_config(db, spec.key, tenant_code)


def _record_history(
    db: Database,
    actor: str,
    tenant_id: int,
    key: str,
    action: str,
    old: str | None,
    new: str | None,
    reason: str,
) -> None:
    db.execute(
        "INSERT INTO tenant_config_history (tenant_id, config_key, action, old_value,"
        " new_value, actor, reason, changed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant_id,
            key,
            action,
            old,
            new,
            actor,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )


def effective_config(db: Database, key: str, tenant_code: str | None = None) -> dict[str, Any]:
    """Resolve one key: tenant value, else global, else the default."""
    spec = get_config_key(key)
    tenant_id = 0
    if tenant_code is not None:
        tenant_id = int(get_tenant(db, tenant_code)["id"])
    # One query for both scopes; resolution order is applied here so
    # the source label can never disagree with the value returned.
    rows = db.query(
        "SELECT tenant_id, value_text, updated_by, updated_at FROM tenant_config_values"
        " WHERE config_key = ? AND tenant_id IN (?, 0)",
        (spec.key, tenant_id),
    )
    by_scope = {int(row["tenant_id"]): row for row in rows}
    if tenant_code is not None and tenant_id in by_scope:
        chosen, source = by_scope[tenant_id], "tenant"
    elif 0 in by_scope:
        chosen, source = by_scope[0], "global"
    else:
        chosen, source = None, "default"
    stored = str(chosen["value_text"]) if chosen else spec.default
    return {
        "key": spec.key,
        "type": spec.value_type,
        "tenant_code": tenant_code or "",
        "value": decode_config_value(spec, stored),
        "value_text": stored,
        "display": display_config_value(spec, stored),
        "source": source,
        "default": spec.default,
        "updated_by": str(chosen["updated_by"]) if chosen else "",
        "updated_at": str(chosen["updated_at"]) if chosen else "",
    }


def effective_config_all(db: Database, tenant_code: str | None = None) -> list[dict[str, Any]]:
    """Every declared key resolved for a tenant (or globally)."""
    return [effective_config(db, key, tenant_code) for key in sorted(CONFIG_KEYS)]
