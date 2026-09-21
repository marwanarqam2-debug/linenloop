"""Marketplace reporting: matrix, catalogue, risk and exposure.

The compatibility matrix is the report tenants plan upgrades
from: every approved or suspended listing version against every
registered API version, covered or not, with the API lifecycle
beside it so a covered-but-sunset cell reads as the risk it is.
Marketplace reporting groups listings by category or tier with
installation counts and paid publisher revenue. The risk report
lists approved manifests by score against their tier ceiling,
headroom included, so policy drift is visible before a ceiling
is breached. Exposure reporting names enabled installations
pinned to suspended versions or deprecated and sunset APIs --
the migration list suspension and deprecation create.

Grouping keys come from closed vocabularies and every figure is
recomputed from stored facts. Money is integer cents; ratios are
basis points with their denominators beside them.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_api import list_api_versions
from linenloop.addons_common import CATEGORIES, TIERS, ratio_bps, risk_band
from linenloop.addons_versions import version_covers_api
from linenloop.db import Database, Row

GROUPINGS = ("category", "tier")


def compatibility_matrix(db: Database) -> list[Row]:
    """Approved/suspended versions against every API version."""
    apis = list_api_versions(db, limit=10000)
    versions = db.query(
        "SELECT ver.code AS version_code, ver.semver, ver.status,"
        " ver.api_min_major, ver.api_min_minor,"
        " ver.api_max_major, ver.api_max_minor,"
        " l.code AS listing_code"
        " FROM addons_listing_versions ver"
        " JOIN addons_listings l ON l.id = ver.listing_id"
        " WHERE ver.status IN ('approved', 'suspended')"
        " ORDER BY l.code, ver.major, ver.minor, ver.patch"
    )
    rows: list[Row] = []
    for version in versions:
        for api in apis:
            covered = version_covers_api(version, (int(api["major"]), int(api["minor"])))
            rows.append(
                {
                    "listing_code": version["listing_code"],
                    "version_code": version["version_code"],
                    "semver": version["semver"],
                    "version_status": version["status"],
                    "api_code": api["code"],
                    "api_label": api["label"],
                    "api_status": api["status"],
                    "covered": covered,
                    "installable": bool(
                        covered and version["status"] == "approved" and api["status"] != "sunset"
                    ),
                }
            )
    return rows


def marketplace_report(db: Database, group_by: str = "category") -> list[Row]:
    """Listings, installs and paid revenue by category or tier."""
    grouping = v.require_choice(group_by, GROUPINGS, "group by")
    keys = CATEGORIES if grouping == "category" else TIERS
    column = "category" if grouping == "category" else "tier"
    buckets: dict[str, Row] = {
        key: {
            "group": key,
            "listings": 0,
            "published": 0,
            "enabled_installs": 0,
            "paid_publisher_cents": 0,
            "paid_platform_cents": 0,
        }
        for key in keys
    }
    listings = db.query(
        f"SELECT id, {column} AS bucket, status FROM addons_listings"  # noqa: S608
    )
    for row in listings:
        bucket = buckets[str(row["bucket"])]
        bucket["listings"] = int(bucket["listings"]) + 1
        if row["status"] == "published":
            bucket["published"] = int(bucket["published"]) + 1
    installs = db.query(
        f"SELECT l.{column} AS bucket, COUNT(*) AS n"  # noqa: S608
        " FROM addons_installations i JOIN addons_listings l ON l.id = i.listing_id"
        " WHERE i.status = 'enabled' GROUP BY bucket"
    )
    for row in installs:
        buckets[str(row["bucket"])]["enabled_installs"] = int(row["n"])
    revenue = db.query(
        f"SELECT l.{column} AS bucket,"  # noqa: S608
        " COALESCE(SUM(r.publisher_cents), 0) AS publisher_cents,"
        " COALESCE(SUM(r.platform_cents), 0) AS platform_cents"
        " FROM addons_revenue r JOIN addons_listings l ON l.id = r.listing_id"
        " WHERE r.status = 'paid' GROUP BY bucket"
    )
    for row in revenue:
        bucket = buckets[str(row["bucket"])]
        bucket["paid_publisher_cents"] = int(row["publisher_cents"])
        bucket["paid_platform_cents"] = int(row["platform_cents"])
    return [buckets[key] for key in keys]


def review_funnel(db: Database) -> list[Row]:
    """Review counts at every pipeline state, approval rate included."""
    rows = db.query("SELECT status, COUNT(*) AS n FROM addons_reviews GROUP BY status")
    counts = {str(row["status"]): int(row["n"]) for row in rows}
    decided = counts.get("approved", 0) + counts.get("rejected", 0)
    result: list[Row] = []
    for status in ("submitted", "in_review", "approved", "rejected", "suspended"):
        result.append(
            {
                "status": status,
                "reviews": counts.get(status, 0),
                "decided": decided,
                "approval_rate_bps": ratio_bps(counts.get("approved", 0), decided),
            }
        )
    return result


def risk_report(db: Database, min_risk_bps: int = 0) -> list[Row]:
    """Approved manifests by risk score, ceiling headroom shown."""
    v.require_int(min_risk_bps, "minimum risk basis points", 0, 10000)
    from linenloop.addons_common import TIER_CEILINGS

    rows = db.query(
        "SELECT m.code AS manifest_code, m.risk_bps, m.network_egress,"
        " ver.code AS version_code, ver.semver, l.code AS listing_code,"
        " l.tier, l.publisher"
        " FROM addons_manifests m"
        " JOIN addons_listing_versions ver ON ver.id = m.version_id"
        " JOIN addons_listings l ON l.id = ver.listing_id"
        " WHERE m.status = 'approved' AND m.risk_bps >= ?"
        " ORDER BY m.risk_bps DESC, m.code",
        (min_risk_bps,),
    )
    for row in rows:
        ceiling = TIER_CEILINGS[str(row["tier"])][0]
        row["ceiling_bps"] = ceiling
        row["headroom_bps"] = ceiling - int(row["risk_bps"])
        row["risk_band"] = risk_band(int(row["risk_bps"]))
    return rows


def exposure_report(db: Database) -> list[Row]:
    """Enabled installs on suspended versions or dying APIs."""
    rows = db.query(
        "SELECT i.code AS installation_code, i.tenant, i.site,"
        " l.code AS listing_code, ver.code AS version_code, ver.semver,"
        " ver.status AS version_status, a.code AS api_code,"
        " a.major AS api_major, a.minor AS api_minor,"
        " a.status AS api_status, a.sunset_on"
        " FROM addons_installations i"
        " JOIN addons_listings l ON l.id = i.listing_id"
        " JOIN addons_listing_versions ver ON ver.id = i.version_id"
        " JOIN addons_api_versions a ON a.id = i.api_version_id"
        " WHERE i.status = 'enabled'"
        " AND (ver.status = 'suspended'"
        "      OR a.status IN ('deprecated', 'sunset')"
        "      OR l.status IN ('suspended', 'retired'))"
        " ORDER BY i.tenant, i.site, i.code"
    )
    for row in rows:
        row["api_label"] = f"{row['api_major']}.{row['api_minor']}"
        if row["version_status"] == "suspended":
            row["exposure"] = "suspended_version"
        elif row["api_status"] == "sunset":
            row["exposure"] = "sunset_api"
        elif row["api_status"] == "deprecated":
            row["exposure"] = "deprecated_api"
        else:
            row["exposure"] = "suspended_listing"
    return rows
