"""Declaring and deciding sandbox permissions.

Capabilities and scopes are added to a draft manifest one at a
time, each addition re-scored against every tier ceiling before
it lands, so a manifest can never sit even in draft above what
its tier allows -- the refusal names the ceiling, not a later
surprise at approval. A write scope supersedes a read scope for
the same entity kind, scored once at the stronger weight.
Approval is a second-person act against the declarer, rechecks
the ceilings and the stored score, and freezes the permission
set: changing the ask means a new version, not an edit under
tenants who installed against the declaration they read.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_common import CAPABILITIES, CHILD_TABLES, ENTITY_KINDS
from linenloop.addons_manifests import (
    check_ceilings,
    draft_manifest,
    get_manifest,
    manifest_permissions,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import audit_row, child_inserter, require_second_person

_insert_permission = child_inserter(CHILD_TABLES)


@mutation
def add_capability(db: Database, actor: str, manifest_code: str, capability: str) -> Row:
    """Declare one allowlisted capability on a draft manifest."""
    manifest = draft_manifest(db, manifest_code)
    name = v.require_choice(capability, CAPABILITIES, "capability")
    current = manifest_permissions(db, int(manifest["id"]))
    if any(row["kind"] == "capability" and row["name"] == name for row in current):
        raise ConflictError(f"manifest {manifest_code} already declares {name}")
    candidate = [
        *current,
        {"kind": "capability", "name": name, "access": "use", "entity_kind": ""},
    ]
    risk = check_ceilings(manifest, candidate)
    _insert_permission(
        db,
        "addons_permissions",
        {
            "manifest_id": manifest["id"],
            "kind": "capability",
            "name": name,
            "access": "use",
            "entity_kind": "",
        },
    )
    db.execute("UPDATE addons_manifests SET risk_bps = ? WHERE id = ?", (risk, manifest["id"]))
    audit_row(
        db,
        actor,
        "addons_manifest.capability",
        "addons_manifest",
        int(manifest["id"]),
        {"code": manifest_code, "capability": name, "risk_bps": risk},
    )
    return get_manifest(db, manifest_code)


@mutation
def add_scope(db: Database, actor: str, manifest_code: str, entity_kind: str, access: str) -> Row:
    """Declare a read or write data scope on a draft manifest.

    A write scope supersedes a read scope for the same entity
    kind rather than stacking both weights: the ask is the
    stronger one, scored once. Declaring read where write already
    stands is refused as a downgrade nobody asked the sandbox for.
    """
    manifest = draft_manifest(db, manifest_code)
    entity = v.require_choice(entity_kind, ENTITY_KINDS, "entity kind")
    level = v.require_choice(access, ("read", "write"), "access")
    current = manifest_permissions(db, int(manifest["id"]))
    existing = [row for row in current if row["kind"] == "scope" and row["entity_kind"] == entity]
    if existing and existing[0]["access"] == level:
        raise ConflictError(f"manifest {manifest_code} already declares {level} on {entity}")
    if existing and level == "read":
        raise ConflictError(
            f"manifest {manifest_code} already declares write on {entity}; read adds nothing"
        )
    kept = [row for row in current if not (row["kind"] == "scope" and row["entity_kind"] == entity)]
    candidate = [
        *kept,
        {"kind": "scope", "name": entity, "access": level, "entity_kind": entity},
    ]
    risk = check_ceilings(manifest, candidate)
    if existing:
        db.execute(
            "DELETE FROM addons_permissions WHERE manifest_id = ?"
            " AND kind = 'scope' AND entity_kind = ?",
            (manifest["id"], entity),
        )
    _insert_permission(
        db,
        "addons_permissions",
        {
            "manifest_id": manifest["id"],
            "kind": "scope",
            "name": entity,
            "access": level,
            "entity_kind": entity,
        },
    )
    db.execute("UPDATE addons_manifests SET risk_bps = ? WHERE id = ?", (risk, manifest["id"]))
    audit_row(
        db,
        actor,
        "addons_manifest.scope",
        "addons_manifest",
        int(manifest["id"]),
        {
            "code": manifest_code,
            "entity_kind": entity,
            "access": level,
            "risk_bps": risk,
        },
    )
    return get_manifest(db, manifest_code)


@mutation
def decide_manifest(db: Database, actor: str, code: str, decision: str, on: str) -> Row:
    """Approve or reject a manifest (second person, ceiling rechecked).

    An empty manifest cannot be approved: a version that declares
    nothing has not been reviewed for anything, and approving it
    would let a later version claim the stamp. Rejection is also
    second-person, so a declarer cannot quietly bury their own ask.
    """
    manifest = draft_manifest(db, code)
    target = v.require_choice(decision, ("approved", "rejected"), "decision")
    day = v.parse_date(on, "decision date")
    require_second_person(actor, str(manifest["declared_by"]), f"deciding manifest {code}")
    permissions = manifest_permissions(db, int(manifest["id"]))
    if target == "approved":
        if not permissions:
            raise ConflictError(f"manifest {code} declares no permissions to approve")
        risk = check_ceilings(manifest, permissions)
        if risk != int(manifest["risk_bps"]):
            raise ConflictError(
                f"manifest {code} risk {manifest['risk_bps']} bps does not"
                f" reconcile with its permissions ({risk} bps)"
            )
    db.execute(
        "UPDATE addons_manifests SET status = ?, approved_by = ?, approved_on = ? WHERE id = ?",
        (
            target,
            actor if target == "approved" else "",
            day.isoformat() if target == "approved" else "",
            manifest["id"],
        ),
    )
    audit_row(
        db,
        actor,
        f"addons_manifest.{target}",
        "addons_manifest",
        int(manifest["id"]),
        {"code": code, "on": day.isoformat(), "risk_bps": manifest["risk_bps"]},
    )
    return get_manifest(db, code)
