"""Addons readiness digest: what the marketplace owner asks daily.

Counts the catalogue (published listings, approved versions), the
pipeline (reviews submitted and in review), the sandbox
(approved manifests, the highest risk score standing), the
installed base (enabled installations, exposure on suspended
versions or dying APIs), API lifecycle pressure (deprecated
versions inside the sunset window) and money waiting (approved
settlements unpaid, open metering periods). ``ready`` is false
exactly when tenants are exposed or money is stuck past its
decision: enabled installs on suspended versions or sunset APIs,
a deprecated API past its sunset date with installs pinned, or
approved settlements still unpaid. Drafts and open reviews are
merely unfinished. Dates are explicit.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_api import sunset_exposure
from linenloop.addons_moderation import suspended_versions
from linenloop.addons_reports import exposure_report, review_funnel, risk_report
from linenloop.db import Database, Row


def _count(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def _sum(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    row = db.query_one(sql, params)
    return int(row["total"]) if row and row["total"] is not None else 0


def addons_overview(db: Database, as_of: str, window_days: int = 90) -> Row:
    day = v.parse_date(as_of, "as of date")
    v.require_int(window_days, "window days", 0, 3650)
    exposure = exposure_report(db)
    hard_exposure = [
        row for row in exposure if row["exposure"] in ("suspended_version", "sunset_api")
    ]
    sunsets = sunset_exposure(db, as_of, window_days)
    overdue_sunsets = [
        row for row in sunsets if int(row["days_left"]) < 0 and int(row["enabled_installs"]) > 0
    ]
    risks = risk_report(db)
    suspended = suspended_versions(db)
    funnel = {row["status"]: row for row in review_funnel(db)}
    unpaid = _count(db, "SELECT COUNT(*) AS n FROM addons_revenue WHERE status = 'approved'")
    return {
        "as_of": day.isoformat(),
        "window_days": window_days,
        "published_listings": _count(
            db, "SELECT COUNT(*) AS n FROM addons_listings WHERE status = 'published'"
        ),
        "draft_listings": _count(
            db, "SELECT COUNT(*) AS n FROM addons_listings WHERE status = 'draft'"
        ),
        "suspended_listings": _count(
            db, "SELECT COUNT(*) AS n FROM addons_listings WHERE status = 'suspended'"
        ),
        "approved_versions": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_listing_versions WHERE status = 'approved'",
        ),
        "reviews_open": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_reviews WHERE status IN ('submitted', 'in_review')",
        ),
        "approved_manifests": _count(
            db, "SELECT COUNT(*) AS n FROM addons_manifests WHERE status = 'approved'"
        ),
        "highest_risk_bps": int(risks[0]["risk_bps"]) if risks else 0,
        "enabled_installations": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_installations WHERE status = 'enabled'",
        ),
        "exposed_installations": len(exposure),
        "hard_exposed_installations": len(hard_exposure),
        "deprecated_apis": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_api_versions WHERE status = 'deprecated'",
        ),
        "sunsets_in_window": len(sunsets),
        "overdue_sunsets": len(overdue_sunsets),
        "open_usage_periods": _count(
            db, "SELECT COUNT(*) AS n FROM addons_usage WHERE status = 'open'"
        ),
        "unpaid_settlements": unpaid,
        "unpaid_publisher_cents": _sum(
            db,
            "SELECT COALESCE(SUM(publisher_cents), 0) AS total"
            " FROM addons_revenue WHERE status = 'approved'",
        ),
        "paid_publisher_cents": _sum(
            db,
            "SELECT COALESCE(SUM(publisher_cents), 0) AS total"
            " FROM addons_revenue WHERE status = 'paid'",
        ),
        "suspended_versions": len(suspended),
        "suspended_enabled_installs": sum(int(row["enabled_installs"]) for row in suspended),
        "reviews_submitted": int(funnel["submitted"]["reviews"]),
        "reviews_in_review": int(funnel["in_review"]["reviews"]),
        "approval_rate_bps": int(funnel["approved"]["approval_rate_bps"]),
        "stable_apis": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_api_versions WHERE status = 'stable'",
        ),
        "preview_apis": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_api_versions WHERE status = 'preview'",
        ),
        "sunset_apis": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_api_versions WHERE status = 'sunset'",
        ),
        "breaking_changes": _count(
            db,
            "SELECT COUNT(*) AS n FROM addons_api_changes WHERE classification = 'breaking'",
        ),
        "total_seats": _sum(
            db,
            "SELECT COALESCE(SUM(seats), 0) AS total FROM addons_installations"
            " WHERE status = 'enabled'",
        ),
        "open_overage_cents": _sum(
            db,
            "SELECT COALESCE(SUM(overage_cents), 0) AS total FROM addons_usage"
            " WHERE status = 'open'",
        ),
        "closed_overage_cents": _sum(
            db,
            "SELECT COALESCE(SUM(overage_cents), 0) AS total FROM addons_usage"
            " WHERE status = 'closed'",
        ),
        "draft_settlements": _count(
            db, "SELECT COUNT(*) AS n FROM addons_revenue WHERE status = 'draft'"
        ),
        "ready": not hard_exposure and not overdue_sunsets and unpaid == 0,
    }
