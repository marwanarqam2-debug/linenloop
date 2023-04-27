"""Configuration reporting: diff, stored list, history, validation.

Split from :mod:`linenloop.tenancy_config` at the read seam;
resolution and mutation stay there.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.errors import ValidationError
from linenloop.money import format_cents
from linenloop.tenancy import get_tenant
from linenloop.tenancy_config import effective_config, effective_config_all
from linenloop.tenancy_config_keys import CONFIG_KEYS, ConfigKey, get_config_key, parse_config_value


def config_diff(db: Database, tenant_code: str) -> list[dict[str, Any]]:
    """Keys where a tenant's effective value differs from the global one."""
    get_tenant(db, tenant_code)
    diffs: list[dict[str, Any]] = []
    for key in sorted(CONFIG_KEYS):
        tenant_value = effective_config(db, key, tenant_code)
        global_value = effective_config(db, key)
        if tenant_value["value_text"] != global_value["value_text"]:
            diffs.append(
                {
                    "key": key,
                    "tenant_value": tenant_value["display"],
                    "tenant_source": tenant_value["source"],
                    "global_value": global_value["display"],
                    "global_source": global_value["source"],
                }
            )
    return diffs


def list_config_values(db: Database, tenant_code: str | None = None, limit: int = 500) -> list[Row]:
    """Stored (not resolved) values: global rows plus one tenant's."""
    v.require_int(limit, "limit", 1, 10000)
    tenant_id: int | None = None
    if tenant_code is not None:
        tenant_id = int(get_tenant(db, tenant_code)["id"])
    return db.query(
        "SELECT c.id, COALESCE(t.code, '') AS tenant_code, c.config_key, c.value_text,"
        " c.updated_by, c.updated_at FROM tenant_config_values c"
        " LEFT JOIN tenants t ON t.id = c.tenant_id"
        " WHERE (? IS NULL OR c.tenant_id = ?) ORDER BY c.config_key, tenant_code LIMIT ?",
        (tenant_id, tenant_id, limit),
    )


def config_history(
    db: Database,
    key: str | None = None,
    tenant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if key is not None:
        key = get_config_key(key).key
    tenant_id: int | None = None
    if tenant_code is not None:
        tenant_id = int(get_tenant(db, tenant_code)["id"])
    return db.query(
        "SELECT h.id, COALESCE(t.code, '') AS tenant_code, h.config_key, h.action,"
        " h.old_value, h.new_value, h.actor, h.reason, h.changed_at"
        " FROM tenant_config_history h LEFT JOIN tenants t ON t.id = h.tenant_id"
        " WHERE (? IS NULL OR h.config_key = ?) AND (? IS NULL OR h.tenant_id = ?)"
        " ORDER BY h.id DESC LIMIT ?",
        (key, key, tenant_id, tenant_id, limit),
    )


def validate_stored_config(db: Database) -> list[dict[str, Any]]:
    """Stored rows that no longer parse: unknown keys, bad values, orphans.

    The domain refuses to write these, so any found arrived by import
    or direct edit; the doctor surfaces them instead of resolution
    failing later at read time.
    """
    problems: list[dict[str, Any]] = []
    rows = db.query(
        "SELECT c.id, c.tenant_id, COALESCE(t.code, '') AS tenant_code, c.config_key,"
        " c.value_text FROM tenant_config_values c"
        " LEFT JOIN tenants t ON t.id = c.tenant_id ORDER BY c.id"
    )
    for row in rows:
        problem = ""
        spec = CONFIG_KEYS.get(str(row["config_key"]))
        if int(row["tenant_id"]) != 0 and not row["tenant_code"]:
            problem = "tenant no longer exists"
        elif spec is None:
            problem = "unknown config key"
        else:
            try:
                canonical = parse_config_value(
                    spec, _operator_spelling(spec, str(row["value_text"]))
                )
            except ValidationError as exc:
                problem = exc.message
            else:
                if canonical != str(row["value_text"]):
                    problem = "value is not in canonical form"
        if problem:
            problems.append(
                {
                    "id": int(row["id"]),
                    "tenant_code": row["tenant_code"],
                    "key": row["config_key"],
                    "value_text": row["value_text"],
                    "problem": problem,
                }
            )
    return problems


def _operator_spelling(spec: ConfigKey, stored: str) -> str:
    """Canonical text back to operator spelling for re-validation.

    Money is stored as cents but entered as a decimal amount, so a
    stored ``150`` must be checked as ``1.50``, not as 150.00.
    """
    if spec.value_type == "money_cents":
        try:
            return format_cents(int(stored))
        except ValueError:
            return stored
    return stored


def config_snapshot(db: Database, tenant_code: str | None = None) -> str:
    """Effective configuration as stable JSON, for diffing two tenants."""
    payload = {row["key"]: row["value"] for row in effective_config_all(db, tenant_code)}
    return json.dumps(payload, indent=2, sort_keys=True)
