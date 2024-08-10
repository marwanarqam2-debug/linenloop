"""Tenant membership and data-isolation guards.

Membership assigns existing entities to a tenant. Six kinds are
assignable -- customer, site, plant, user, staff and contract -- which
covers the records that carry operational data and the references
between them. A site is named ``CUSTOMER/site`` because site codes are
only unique per customer; every other kind uses its plain code.

Isolation is judged on the reference graph between assignable
entities: a site points at its customer, a contract at its customer,
site and plant, a staff member at their home plant, a user at their
staff record. When both ends of a reference are assigned to different
tenants, data has crossed the boundary and the isolation report flags
it. Unassigned entities are reported separately as coverage gaps, not
violations: gradual adoption must not read as corruption.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.records import insert_audited
from linenloop.tenancy import get_tenant, require_active_tenant
from linenloop.tenancy_graph import _related_violations

ENTITY_KINDS = ("customer", "site", "plant", "user", "staff", "contract")

# One existence query per kind, all bound parameters. The site query
# builds the canonical CUSTOMER/site reference in SQL so membership,
# edges and coverage all spell it identically.
_EXISTENCE: dict[str, str] = {
    "customer": "SELECT id, code AS ref, name, status FROM customers WHERE code = ?",
    "site": (
        "SELECT s.id, cu.code || '/' || s.code AS ref, s.name, s.status"
        " FROM customer_sites s JOIN customers cu ON cu.id = s.customer_id"
        " WHERE cu.code = ? AND s.code = ?"
    ),
    "plant": "SELECT id, code AS ref, name, status FROM plants WHERE code = ?",
    "user": "SELECT id, code AS ref, name, status FROM app_users WHERE code = ?",
    "staff": "SELECT id, code AS ref, name, status FROM staff WHERE code = ?",
    "contract": "SELECT id, code AS ref, code AS name, status FROM contracts WHERE code = ?",
}

_ALL_REFS: dict[str, str] = {
    "customer": "SELECT code AS ref FROM customers ORDER BY code",
    "site": (
        "SELECT cu.code || '/' || s.code AS ref FROM customer_sites s"
        " JOIN customers cu ON cu.id = s.customer_id ORDER BY ref"
    ),
    "plant": "SELECT code AS ref FROM plants ORDER BY code",
    "user": "SELECT code AS ref FROM app_users ORDER BY code",
    "staff": "SELECT code AS ref FROM staff ORDER BY code",
    "contract": "SELECT code AS ref FROM contracts ORDER BY code",
}


def canonical_ref(kind: str, ref: str) -> str:
    """Validate an entity reference and return its canonical spelling."""
    kind = v.require_choice(kind, ENTITY_KINDS, "entity kind")
    if kind == "site":
        customer, sep, site = ref.strip().partition("/")
        if not sep or "/" in site:
            raise ValidationError(f"site reference looks like CUSTOMER/site: {ref!r}")
        return f"{v.require_code(customer, 'customer code')}/{v.require_code(site, 'site code')}"
    return v.require_code(ref, f"{kind} code")


def resolve_entity(db: Database, kind: str, ref: str) -> dict[str, Any]:
    """Fetch an assignable entity or raise the typed not-found."""
    kind = v.require_choice(kind, ENTITY_KINDS, "entity kind")
    canonical = canonical_ref(kind, ref)
    params: tuple[str, ...] = tuple(canonical.split("/")) if kind == "site" else (canonical,)
    row = db.query_one(_EXISTENCE[kind], params)
    if row is None:
        raise NotFoundError(f"no such {kind}: {canonical}")
    return {
        "entity_kind": kind,
        "entity_ref": canonical,
        "entity_id": int(row["id"]),
        "name": row["name"],
        "status": row["status"],
    }


def tenant_of(db: Database, kind: str, ref: str) -> str | None:
    """The tenant code owning an entity, or None when unassigned.

    The entity need not exist for this lookup: guards call it on the
    way to deciding, and a missing entity is the caller's error to
    raise with its own context.
    """
    kind = v.require_choice(kind, ENTITY_KINDS, "entity kind")
    canonical = canonical_ref(kind, ref)
    row = db.query_one(
        "SELECT t.code AS tenant_code FROM tenant_members m"
        " JOIN tenants t ON t.id = m.tenant_id"
        " WHERE m.entity_kind = ? AND m.entity_ref = ?",
        (kind, canonical),
    )
    return str(row["tenant_code"]) if row else None


def _member_row(db: Database, kind: str, ref: str) -> Row | None:
    return db.query_one(
        "SELECT m.*, t.code AS tenant_code FROM tenant_members m"
        " JOIN tenants t ON t.id = m.tenant_id"
        " WHERE m.entity_kind = ? AND m.entity_ref = ?",
        (kind, ref),
    )


@mutation
def assign_entity(
    db: Database,
    actor: str,
    tenant_code: str,
    kind: str,
    ref: str,
    note: str = "",
    strict: bool = False,
) -> dict[str, Any]:
    """Assign an entity to a tenant.

    Assignment itself never silently creates a cross-tenant reference:
    the result names any related entities owned elsewhere, and with
    ``strict`` the assignment is refused instead. Non-strict mode
    exists for migrations-in-progress, where the isolation report --
    not a blocked operator -- is how the remaining crossings surface.
    """
    tenant = require_active_tenant(db, tenant_code)
    entity = resolve_entity(db, kind, ref)
    existing = _member_row(db, entity["entity_kind"], entity["entity_ref"])
    if existing is not None:
        if str(existing["tenant_code"]) == tenant_code:
            raise ConflictError(
                f"{kind} {entity['entity_ref']} is already assigned to tenant {tenant_code}"
            )
        raise ConflictError(
            f"{kind} {entity['entity_ref']} belongs to tenant {existing['tenant_code']};"
            " reassign it explicitly"
        )
    violations = _related_violations(db, entity["entity_kind"], entity["entity_ref"], tenant_code)
    if strict and violations:
        raise ConflictError(
            f"assigning {kind} {entity['entity_ref']} to {tenant_code} would cross tenants:"
            f" {violations[0]['relation']} {violations[0]['other_ref']}"
            f" belongs to {violations[0]['other_tenant']}"
        )
    insert_audited(
        db,
        actor,
        "tenant_members",
        "tenant_member",
        "tenant.assign",
        {
            "tenant_id": tenant["id"],
            "entity_kind": entity["entity_kind"],
            "entity_ref": entity["entity_ref"],
            "note": v.optional_text(note, "note"),
            "assigned_by": actor,
            "assigned_at": utc_now(),
        },
        {"tenant": tenant_code, "kind": kind, "ref": entity["entity_ref"]},
        allowed=frozenset({"tenant_members"}),
    )
    return {
        "tenant_code": tenant_code,
        "entity_kind": entity["entity_kind"],
        "entity_ref": entity["entity_ref"],
        "related_violations": violations,
    }


@mutation
def reassign_entity(
    db: Database,
    actor: str,
    tenant_code: str,
    kind: str,
    ref: str,
    strict: bool = False,
) -> dict[str, Any]:
    """Move an assigned entity to another tenant, audited as a move."""
    tenant = require_active_tenant(db, tenant_code)
    entity = resolve_entity(db, kind, ref)
    existing = _member_row(db, entity["entity_kind"], entity["entity_ref"])
    if existing is None:
        raise NotFoundError(f"{kind} {entity['entity_ref']} is not assigned to any tenant")
    if str(existing["tenant_code"]) == tenant_code:
        raise ConflictError(f"{kind} {entity['entity_ref']} already belongs to {tenant_code}")
    violations = _related_violations(db, entity["entity_kind"], entity["entity_ref"], tenant_code)
    if strict and violations:
        raise ConflictError(
            f"moving {kind} {entity['entity_ref']} to {tenant_code} would cross tenants:"
            f" {violations[0]['relation']} {violations[0]['other_ref']}"
            f" belongs to {violations[0]['other_tenant']}"
        )
    db.execute(
        "UPDATE tenant_members SET tenant_id = ?, assigned_by = ?, assigned_at = ? WHERE id = ?",
        (tenant["id"], actor, utc_now(), existing["id"]),
    )
    db.audit(
        actor,
        "tenant.reassign",
        "tenant_member",
        int(existing["id"]),
        {
            "kind": kind,
            "ref": entity["entity_ref"],
            "from": existing["tenant_code"],
            "to": tenant_code,
        },
    )
    return {
        "tenant_code": tenant_code,
        "entity_kind": entity["entity_kind"],
        "entity_ref": entity["entity_ref"],
        "previous_tenant": existing["tenant_code"],
        "related_violations": violations,
    }


@mutation
def unassign_entity(db: Database, actor: str, kind: str, ref: str) -> dict[str, Any]:
    """Remove an entity from its tenant, whatever that tenant's status.

    Unassigning must stay possible for suspended tenants: it is how a
    tenant is emptied before closure, and blocking it would trap rows.
    """
    kind = v.require_choice(kind, ENTITY_KINDS, "entity kind")
    canonical = canonical_ref(kind, ref)
    existing = _member_row(db, kind, canonical)
    if existing is None:
        raise NotFoundError(f"{kind} {canonical} is not assigned to any tenant")
    db.execute("DELETE FROM tenant_members WHERE id = ?", (existing["id"],))
    db.audit(
        actor,
        "tenant.unassign",
        "tenant_member",
        int(existing["id"]),
        {"tenant": existing["tenant_code"], "kind": kind, "ref": canonical},
    )
    return {
        "tenant_code": existing["tenant_code"],
        "entity_kind": kind,
        "entity_ref": canonical,
        "unassigned": True,
    }


def list_members(
    db: Database,
    tenant_code: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if tenant_code is not None:
        get_tenant(db, tenant_code)
    if kind is not None:
        kind = v.require_choice(kind, ENTITY_KINDS, "entity kind")
    return db.query(
        "SELECT m.id, t.code AS tenant_code, m.entity_kind, m.entity_ref, m.note,"
        " m.assigned_by, m.assigned_at FROM tenant_members m"
        " JOIN tenants t ON t.id = m.tenant_id"
        " WHERE (? IS NULL OR t.code = ?) AND (? IS NULL OR m.entity_kind = ?)"
        " ORDER BY t.code, m.entity_kind, m.entity_ref LIMIT ?",
        (tenant_code, tenant_code, kind, kind, limit),
    )
