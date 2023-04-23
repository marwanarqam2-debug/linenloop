"""Flag reporting: matrix, override list and change history.

Split from :mod:`linenloop.tenancy_flags` at the read seam; evaluation
and mutation stay there, these are the operator-facing listings.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.tenancy import get_tenant
from linenloop.tenancy_flags import evaluate_flag, get_flag


def flag_matrix(db: Database, code: str) -> list[dict[str, Any]]:
    """One flag evaluated for every tenant, plus the global answer."""
    get_flag(db, code)
    rows = [evaluate_flag(db, code)]
    for tenant in db.query("SELECT code FROM tenants ORDER BY code"):
        rows.append(evaluate_flag(db, code, str(tenant["code"])))
    return rows


def list_flag_overrides(
    db: Database,
    code: str | None = None,
    tenant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    _validate_filters(db, code, tenant_code, limit)
    return db.query(
        "SELECT o.id, f.code AS flag_code, t.code AS tenant_code, o.state,"
        " o.updated_by, o.updated_at FROM tenant_flag_overrides o"
        " JOIN feature_flags f ON f.id = o.flag_id"
        " JOIN tenants t ON t.id = o.tenant_id"
        " WHERE (? IS NULL OR f.code = ?) AND (? IS NULL OR t.code = ?)"
        " ORDER BY f.code, t.code LIMIT ?",
        (code, code, tenant_code, tenant_code, limit),
    )


def flag_history(
    db: Database,
    code: str | None = None,
    tenant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    tenant_id = _validate_filters(db, code, tenant_code, limit)
    return db.query(
        "SELECT h.id, f.code AS flag_code, COALESCE(t.code, '') AS tenant_code, h.action,"
        " h.old_value, h.new_value, h.actor, h.reason, h.changed_at"
        " FROM tenant_flag_history h JOIN feature_flags f ON f.id = h.flag_id"
        " LEFT JOIN tenants t ON t.id = h.tenant_id"
        " WHERE (? IS NULL OR f.code = ?) AND (? IS NULL OR h.tenant_id = ?)"
        " ORDER BY h.id DESC LIMIT ?",
        (code, code, tenant_id, tenant_id, limit),
    )


def _validate_filters(
    db: Database, code: str | None, tenant_code: str | None, limit: int
) -> int | None:
    """Validate listing filters; returns the tenant id when named."""
    v.require_int(limit, "limit", 1, 10000)
    if code is not None:
        get_flag(db, code)
    if tenant_code is not None:
        return int(get_tenant(db, tenant_code)["id"])
    return None
