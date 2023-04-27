"""Tenants: the organisations whose data must stay apart.

A tenant is a registry record, not a login: it names an organisation
whose customers, sites, plants, users, staff and contracts are grouped
in ``tenant_members`` (see :mod:`linenloop.tenancy_members`) so that
cross-tenant references can be detected and refused. Suspending a
tenant freezes new assignments and tenant-scoped configuration without
hiding its data; closing is terminal and only allowed once nothing is
assigned any more, so a closed tenant never silently owns live rows.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_coded,
)

TENANT_KINDS = ("operator", "franchise", "partner", "internal")
TENANT_STATUSES = ("active", "suspended", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    # Closed is terminal, like a closed customer: reopening would
    # resurrect assignments and settings settled at closure.
    "closed": (),
}


@mutation
def add_tenant(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str = "operator",
    contact_email: str = "",
    notes: str = "",
) -> Row:
    """Register a tenant. The code is caller-supplied, as everywhere."""
    code = v.require_code(code, "tenant code")
    ensure_new_code(db, "tenants", code, "tenant")
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO tenants (code, name, kind, contact_email, notes, status,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(kind, TENANT_KINDS, "tenant kind"),
            v.require_email(contact_email, "contact email"),
            v.optional_text(notes, "notes"),
            now,
            now,
        ),
    )
    db.audit(actor, "tenant.add", "tenant", int(cursor.lastrowid or 0), {"code": code})
    return get_tenant(db, code)


def get_tenant(db: Database, code: str) -> Row:
    return fetch_by_code(db, "SELECT * FROM tenants WHERE code = ?", code, "tenant", "tenant code")


def list_tenants(
    db: Database, status: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    filters: list[tuple[str, object]] = []
    if status is not None:
        filters.append(("status", v.require_choice(status, TENANT_STATUSES, "status")))
    if kind is not None:
        filters.append(("kind", v.require_choice(kind, TENANT_KINDS, "tenant kind")))
    return list_coded(db, "tenants", limit, *filters)


def require_active_tenant(db: Database, code: str) -> Row:
    """Fetch a tenant that may still take assignments and settings.

    Reads stay allowed for suspended and closed tenants; this guard is
    for mutations, where quietly configuring a suspended organisation
    would defeat the point of suspending it.
    """
    tenant = get_tenant(db, code)
    if tenant["status"] != "active":
        raise StateError(f"tenant {code} is {tenant['status']}; only active tenants accept changes")
    return tenant


@mutation
def update_tenant(
    db: Database,
    actor: str,
    code: str,
    name: str | None = None,
    contact_email: str | None = None,
    notes: str | None = None,
) -> Row:
    """Update the descriptive fields; code, kind and status are fixed here."""
    tenant = get_tenant(db, code)
    if tenant["status"] == "closed":
        raise StateError(f"tenant {code} is closed")
    updates: dict[str, str] = {}
    if name is not None:
        updates["name"] = v.require_text(name, "name")
    if contact_email is not None:
        updates["contact_email"] = v.require_email(contact_email, "contact email")
    if notes is not None:
        updates["notes"] = v.optional_text(notes, "notes")
    if not updates:
        raise StateError("nothing to update: pass a name, contact email or notes")
    # Column names come from the fixed dict above, never from input.
    assignments = ", ".join(f"{column} = ?" for column in updates)
    db.execute(
        f"UPDATE tenants SET {assignments}, updated_at = ? WHERE id = ?",  # noqa: S608
        (*updates.values(), utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.update",
        "tenant",
        int(tenant["id"]),
        {"code": code, "fields": sorted(updates)},
    )
    return get_tenant(db, code)


@mutation
def set_tenant_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Move a tenant between active, suspended and closed.

    Closing refuses while members, configuration values or flag
    overrides remain: those rows would otherwise point at a tenant
    nobody may configure or unassign from through the normal guards.
    """
    status = v.require_choice(status, TENANT_STATUSES, "status")
    tenant = get_tenant(db, code)
    check_transition(str(tenant["status"]), status, _TRANSITIONS, "tenant", code)
    if status == "closed":
        blockers = _closure_blockers(db, int(tenant["id"]))
        if any(blockers.values()):
            detail = ", ".join(f"{count} {label}" for label, count in blockers.items() if count)
            raise ConflictError(
                f"tenant {code} still has {detail}; unassign and unset them before closing"
            )
    db.execute(
        "UPDATE tenants SET status = ?, updated_at = ? WHERE id = ?",
        (status, utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        "tenant.status",
        "tenant",
        int(tenant["id"]),
        {"code": code, "from": tenant["status"], "to": status},
    )
    return get_tenant(db, code)


def _closure_blockers(db: Database, tenant_id: int) -> dict[str, int]:
    row = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM tenant_members WHERE tenant_id = ?) AS members,"
        " (SELECT COUNT(*) FROM tenant_config_values WHERE tenant_id = ?) AS config_values,"
        " (SELECT COUNT(*) FROM tenant_flag_overrides WHERE tenant_id = ?) AS flag_overrides",
        (tenant_id, tenant_id, tenant_id),
    )
    if row is None:
        return {}
    return {label: int(row[label]) for label in ("members", "config_values", "flag_overrides")}


def tenant_summary(db: Database, code: str) -> dict[str, Any]:
    """One tenant at a glance: members by kind, settings, branding."""
    tenant = get_tenant(db, code)
    tenant_id = int(tenant["id"])
    members = {
        str(row["entity_kind"]): int(row["n"])
        for row in db.query(
            "SELECT entity_kind, COUNT(*) AS n FROM tenant_members"
            " WHERE tenant_id = ? GROUP BY entity_kind",
            (tenant_id,),
        )
    }
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM tenant_config_values WHERE tenant_id = ?) AS config_values,"
        " (SELECT COUNT(*) FROM tenant_flag_overrides WHERE tenant_id = ?) AS flag_overrides",
        (tenant_id, tenant_id),
    )
    return {
        "code": tenant["code"],
        "name": tenant["name"],
        "kind": tenant["kind"],
        "status": tenant["status"],
        "theme_code": tenant["theme_code"] or "",
        "locale_code": tenant["locale_code"] or "",
        "members": members,
        "member_total": sum(members.values()),
        "config_values": int(counts["config_values"]) if counts else 0,
        "flag_overrides": int(counts["flag_overrides"]) if counts else 0,
    }


def tenancy_overview(db: Database) -> dict[str, Any]:
    """Registry-wide counts: tenants by status, members by kind."""
    by_status = {
        str(row["status"]): int(row["n"])
        for row in db.query("SELECT status, COUNT(*) AS n FROM tenants GROUP BY status")
    }
    by_kind = {
        str(row["entity_kind"]): int(row["n"])
        for row in db.query(
            "SELECT entity_kind, COUNT(*) AS n FROM tenant_members GROUP BY entity_kind"
        )
    }
    return {
        "tenants": sum(by_status.values()),
        "tenants_by_status": by_status,
        "members": sum(by_kind.values()),
        "members_by_kind": by_kind,
    }


# Tenant branding assignments (theme/locale) share one shape: a code
# column on tenants, an audit action, and a usage count. The column
# and table names come only from this closed allowlist.
_ASSIGNMENT_COLUMNS = {
    "theme_code": ("theme", "theme"),
    "locale_code": ("locale", "locale profile"),
}
_USAGE_TABLES = {"document_themes": "theme_code", "locale_profiles": "locale_code"}


def clear_tenant_assignment(db: Database, actor: str, tenant_code: str, column: str) -> Row:
    """Clear a tenant's theme/locale assignment, audited."""
    assignment = _ASSIGNMENT_COLUMNS.get(column)
    if assignment is None:
        raise StateError(f"unknown tenant assignment column: {column}")
    label, noun = assignment
    tenant = get_tenant(db, tenant_code)
    if not tenant[column]:
        raise StateError(f"tenant {tenant_code} has no {noun} assigned")
    db.execute(
        f"UPDATE tenants SET {column} = NULL, updated_at = ? WHERE id = ?",  # noqa: S608
        (utc_now(), tenant["id"]),
    )
    db.audit(
        actor,
        f"tenant.{label}",
        "tenant",
        int(tenant["id"]),
        {"code": tenant_code, label: "", "previous": tenant[column]},
    )
    return get_tenant(db, tenant_code)


def assignment_usage(db: Database, table: str) -> list[dict[str, Any]]:
    """Theme/locale rows with tenant counts, unused ones included."""
    column = _USAGE_TABLES.get(table)
    if column is None:
        raise StateError(f"unknown usage table: {table}")
    rows = db.query(
        f"SELECT x.code, x.name, x.status, COUNT(t.id) AS tenants"  # noqa: S608
        f" FROM {table} x LEFT JOIN tenants t ON t.{column} = x.code"
        " GROUP BY x.code, x.name, x.status ORDER BY x.code"
    )
    return [
        {
            "code": row["code"],
            "name": row["name"],
            "status": row["status"],
            "tenants": int(row["tenants"]),
            "unused": int(row["tenants"]) == 0,
        }
        for row in rows
    ]
