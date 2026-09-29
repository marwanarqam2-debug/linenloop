"""Sandbox permission manifests: declared powers, scored risk.

Every listing version declares exactly what it needs before it
may install: capabilities from a closed allowlist, read or write
data scopes per entity kind, and whether it wants network egress
and to how many hosts. Nothing is implied -- write access is not
granted by read, egress is not granted by a webhook capability,
and a capability the allowlist does not name cannot be declared
at all. This module governs declarations only; no extension code
runs here or anywhere in the round.

Each declaration carries a risk weight in basis points and the
manifest score is their exact sum. Policy ceilings per trust tier
cap the score, the capability count, the write-scope count and
whether egress is allowed at all. The ceiling is checked as each
permission is added and again at approval, so a manifest can
never sit approved above its tier. Declaring and
scoring live here; adding permissions and deciding live in
:mod:`linenloop.addons_permissions`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_common import (
    CAPABILITY_RISK_BPS,
    NETWORK_EGRESS_RISK_BPS,
    SCOPE_RISK_BPS,
    TIER_CEILINGS,
    require_count,
    require_within_ceiling,
    risk_band,
)
from linenloop.addons_versions import get_version
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)

MANIFEST_STATUSES = ("draft", "approved", "rejected")
_MANIFEST_SELECT = (
    "SELECT x.*, ver.code AS version_code, ver.semver,"
    " l.code AS listing_code, l.tier"
    " FROM addons_manifests x"
    " JOIN addons_listing_versions ver ON ver.id = x.version_id"
    " JOIN addons_listings l ON l.id = ver.listing_id"
)


def manifest_permissions(db: Database, manifest_id: int) -> list[Row]:
    return db.query(
        "SELECT kind, name, access, entity_kind FROM addons_permissions"
        " WHERE manifest_id = ? ORDER BY kind, name, entity_kind",
        (manifest_id,),
    )


def score_permissions(permissions: list[Row], network_egress: int) -> int:
    """Exact risk sum of a permission set plus the egress flag."""
    total = NETWORK_EGRESS_RISK_BPS if network_egress else 0
    for row in permissions:
        if row["kind"] == "capability":
            total += CAPABILITY_RISK_BPS[str(row["name"])]
        else:
            total += SCOPE_RISK_BPS[str(row["access"])]
    return total


def _decorate(db: Database, row: Row) -> Row:
    row["permissions"] = manifest_permissions(db, int(row["id"]))
    row["risk_band"] = risk_band(int(row["risk_bps"]))
    row["ceiling_bps"] = TIER_CEILINGS[str(row["tier"])][0]
    return row


@mutation
def declare_manifest(
    db: Database,
    actor: str,
    code: str,
    version_code: str,
    network_egress: bool = False,
    egress_host_count: int = 0,
) -> Row:
    """Declare the sandbox manifest for one listing version.

    One manifest per version. Egress without a host count, or a
    host count without egress, is refused: the declaration must
    say exactly what the sandbox will be asked to allow.
    """
    code = v.require_code(code, "manifest code")
    version = get_version(db, version_code)
    if version["status"] in ("approved", "suspended"):
        raise StateError(
            f"listing version {version_code} is {version['status']};"
            " its manifest was settled at review"
        )
    require_count(egress_host_count, "egress host count", 0, 100)
    if network_egress and egress_host_count < 1:
        raise ValidationError("network egress needs a declared host count")
    if not network_egress and egress_host_count != 0:
        raise ValidationError("egress hosts need the network egress flag")
    tier = str(version["tier"])
    if network_egress and not TIER_CEILINGS[tier][2]:
        raise ConflictError(f"the {tier} tier does not allow network egress")
    existing = db.query_one(
        "SELECT code FROM addons_manifests WHERE version_id = ?", (version["id"],)
    )
    if existing:
        raise ConflictError(
            f"listing version {version_code} already has manifest {existing['code']}"
        )
    risk = NETWORK_EGRESS_RISK_BPS if network_egress else 0
    require_within_ceiling(tier, risk, f"manifest {code}")
    create_coded(
        db,
        actor,
        "addons_manifests",
        "addons_manifest",
        "manifest",
        {
            "code": code,
            "version_id": version["id"],
            "network_egress": 1 if network_egress else 0,
            "egress_host_count": egress_host_count,
            "risk_bps": risk,
            "declared_by": actor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "version": version_code},
    )
    return get_manifest(db, code)


def get_manifest(db: Database, code: str) -> Row:
    return _decorate(db, fetch_coded_row(db, _MANIFEST_SELECT, code, "manifest"))


def list_manifests(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, MANIFEST_STATUSES)
    rows = list_select(db, _MANIFEST_SELECT, "x.code", limit, ("x.status", cleaned))
    return [_decorate(db, row) for row in rows]


def draft_manifest(db: Database, code: str) -> Row:
    manifest = get_manifest(db, code)
    if manifest["status"] != "draft":
        raise StateError(f"manifest {code} is {manifest['status']}; permissions freeze at decision")
    return manifest


def check_ceilings(manifest: Row, permissions: list[Row]) -> int:
    """Score a candidate permission set against every tier ceiling."""
    tier = str(manifest["tier"])
    _ceiling, max_caps, _network, max_writes = TIER_CEILINGS[tier]
    caps = [row for row in permissions if row["kind"] == "capability"]
    writes = [row for row in permissions if row["kind"] == "scope" and row["access"] == "write"]
    if len(caps) > max_caps:
        raise ConflictError(
            f"the {tier} tier allows at most {max_caps} capabilities;"
            f" this manifest asks for {len(caps)}"
        )
    if len(writes) > max_writes:
        raise ConflictError(
            f"the {tier} tier allows at most {max_writes} write scope(s);"
            f" this manifest asks for {len(writes)}"
        )
    risk = score_permissions(permissions, int(manifest["network_egress"]))
    require_within_ceiling(tier, risk, f"manifest {manifest['code']}")
    return risk
