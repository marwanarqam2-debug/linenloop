"""Isolation reporting and guards over tenant membership.

The reference graph and membership map live in
:mod:`linenloop.tenancy_members` (assignment needs them to warn about
crossings it would create); this module is the read side operators
and other code call: the full report, coverage worklists, and the two
guard functions.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import ConflictError
from linenloop.tenancy import get_tenant
from linenloop.tenancy_graph import _edges, _membership_map
from linenloop.tenancy_members import _ALL_REFS, ENTITY_KINDS, canonical_ref, tenant_of


def isolation_report(db: Database, tenant_code: str | None = None) -> dict[str, Any]:
    """Cross-tenant references, orphan members and coverage gaps.

    With ``tenant_code`` only violations touching that tenant are
    listed, which is the question an operator suspending or closing
    one tenant actually asks. Orphan members (the entity was deleted
    or the reference was imported wrongly) are violations of a
    different shape and are always reported in full.
    """
    if tenant_code is not None:
        get_tenant(db, tenant_code)
    owners = _membership_map(db)
    violations: list[dict[str, Any]] = []
    for edge in _edges(db):
        from_tenant = owners.get((edge["from_kind"], edge["from_ref"]))
        to_tenant = owners.get((edge["to_kind"], edge["to_ref"]))
        if from_tenant is None or to_tenant is None or from_tenant == to_tenant:
            continue
        if tenant_code is not None and tenant_code not in (from_tenant, to_tenant):
            continue
        violations.append({**edge, "from_tenant": from_tenant, "to_tenant": to_tenant})
    violations.sort(key=lambda item: (item["relation"], item["from_ref"], item["to_ref"]))
    existing = {kind: {str(row["ref"]) for row in db.query(sql)} for kind, sql in _ALL_REFS.items()}
    orphans = [
        {"entity_kind": kind, "entity_ref": ref, "tenant_code": owner}
        for (kind, ref), owner in sorted(owners.items())
        if ref not in existing[kind]
    ]
    unassigned = {
        kind: len(refs - {ref for (member_kind, ref) in owners if member_kind == kind})
        for kind, refs in existing.items()
    }
    return {
        "tenant_code": tenant_code or "",
        "ok": not violations and not orphans,
        "violations": violations,
        "violation_count": len(violations),
        "orphan_members": orphans,
        "assigned": len(owners),
        "unassigned": unassigned,
        "unassigned_total": sum(unassigned.values()),
    }


def unassigned_entities(
    db: Database, kind: str | None = None, limit: int = 500
) -> list[dict[str, Any]]:
    """Assignable entities with no tenant yet, for adoption worklists."""
    v.require_int(limit, "limit", 1, 10000)
    kinds = (v.require_choice(kind, ENTITY_KINDS, "entity kind"),) if kind else ENTITY_KINDS
    owners = _membership_map(db)
    rows: list[dict[str, Any]] = []
    for entity_kind in kinds:
        for row in db.query(_ALL_REFS[entity_kind]):
            ref = str(row["ref"])
            if (entity_kind, ref) not in owners:
                rows.append({"entity_kind": entity_kind, "entity_ref": ref})
    return rows[:limit]


def check_pair(db: Database, kind_a: str, ref_a: str, kind_b: str, ref_b: str) -> dict[str, Any]:
    """Would linking these two entities cross a tenant boundary?

    Unassigned on either side is not a crossing -- there is no
    boundary to cross yet -- but the answer says so explicitly so a
    caller can decide whether unassigned is acceptable.
    """
    tenant_a = tenant_of(db, kind_a, ref_a)
    tenant_b = tenant_of(db, kind_b, ref_b)
    crossed = tenant_a is not None and tenant_b is not None and tenant_a != tenant_b
    return {
        "kind_a": kind_a,
        "ref_a": canonical_ref(kind_a, ref_a),
        "tenant_a": tenant_a or "",
        "kind_b": kind_b,
        "ref_b": canonical_ref(kind_b, ref_b),
        "tenant_b": tenant_b or "",
        "same_tenant": tenant_a is not None and tenant_a == tenant_b,
        "crossed": crossed,
        "ok": not crossed,
    }


def require_same_tenant(db: Database, kind_a: str, ref_a: str, kind_b: str, ref_b: str) -> None:
    """Guard for other code: refuse a cross-tenant reference.

    Raises :class:`ConflictError` only when both ends are assigned and
    differ; unassigned entities stay linkable so tenancy can be adopted
    gradually without freezing operations.
    """
    result = check_pair(db, kind_a, ref_a, kind_b, ref_b)
    if result["crossed"]:
        raise ConflictError(
            f"{kind_a} {result['ref_a']} belongs to tenant {result['tenant_a']} but"
            f" {kind_b} {result['ref_b']} belongs to tenant {result['tenant_b']}"
        )


def assert_tenant_access(
    db: Database, tenant_code: str, kind: str, ref: str, allow_unassigned: bool = False
) -> None:
    """Guard for other code: an entity must belong to this tenant.

    Stricter than :func:`require_same_tenant`: unassigned is refused
    unless the caller opts in, because "not yet assigned" must not
    quietly mean "visible to every tenant" in access checks.
    """
    get_tenant(db, tenant_code)
    owner = tenant_of(db, kind, ref)
    if owner == tenant_code:
        return
    if owner is None and allow_unassigned:
        return
    if owner is None:
        raise ConflictError(f"{kind} {canonical_ref(kind, ref)} is not assigned to any tenant")
    raise ConflictError(
        f"{kind} {canonical_ref(kind, ref)} belongs to tenant {owner}, not {tenant_code}"
    )
