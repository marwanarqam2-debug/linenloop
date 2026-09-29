"""Seed shapes for the addons round: marketplace to settlement.

API 2.0 and 2.1 are stable, 3.0 is in preview. One verified
subscription listing (4900 cents over 12 months, publisher share
7000 bps) carries version 1.2.0 covering API 2.0 to 2.1. Its
manifest declares egress (1500 bps), webhooks (1200), scheduled
jobs (900), orders write (700) and customers read (200): risk
exactly 4500 bps against the verified ceiling of 5500. Sam
submits, jo reviews all eight criteria to pass and approves, the
listing publishes, and a hospital tenant installs pinned to
1.2.0 on API 2.1. March metering counts 12500 calls against
10000 included at 2 cents: 2500 overage calls, 5000 cents. The
March settlement grosses 100000, refunds 1000, nets 99000 and
splits 69300 publisher / 29700 platform.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    addons_api,
    addons_installs,
    addons_listings,
    addons_manifests,
    addons_metering,
    addons_permissions,
    addons_revenue,
    addons_reviews,
    addons_versions,
)
from linenloop.addons_common import CRITERIA
from linenloop.db import Database

SECOND = "jo"
RISK_BPS = 4500
OVERAGE_CENTS = 5000
PUBLISHER_CENTS = 69_300
PLATFORM_CENTS = 29_700


def api_versions(db: Database) -> None:
    addons_api.add_api_version(db, ACTOR, "API-20", "2.0", "2026-01-01")
    addons_api.move_api_version(db, ACTOR, "API-20", "stable", "2026-02-01")
    addons_api.add_api_version(db, ACTOR, "API-21", "2.1", "2026-06-01")
    addons_api.move_api_version(db, ACTOR, "API-21", "stable", "2026-07-01")
    addons_api.add_api_version(db, ACTOR, "API-30", "3.0", "2027-01-01")


def draft_listing(db: Database) -> None:
    addons_listings.add_listing(
        db,
        ACTOR,
        "ADD-ROUTE",
        "Route optimiser",
        "PUB-ACME",
        "scheduling",
        tier="verified",
        pricing_model="subscription",
        price_cents=4900,
        period_months=12,
        publisher_bps=7000,
        summary="Optimises collection routes nightly.",
    )
    addons_versions.add_version(
        db,
        ACTOR,
        "ADD-ROUTE-V1",
        "ADD-ROUTE",
        "1.2.0",
        "Nightly route optimisation with webhook callbacks.",
        "2.0",
        "2.1",
    )


def declared_manifest(db: Database) -> None:
    addons_manifests.declare_manifest(
        db, ACTOR, "MAN-1", "ADD-ROUTE-V1", network_egress=True, egress_host_count=2
    )
    addons_permissions.add_capability(db, ACTOR, "MAN-1", "webhooks")
    addons_permissions.add_capability(db, ACTOR, "MAN-1", "scheduled_jobs")
    addons_permissions.add_scope(db, ACTOR, "MAN-1", "orders", "write")
    addons_permissions.add_scope(db, ACTOR, "MAN-1", "customers", "read")
    addons_permissions.decide_manifest(db, SECOND, "MAN-1", "approved", "2027-01-20")


def approved_version(db: Database) -> None:
    draft_listing(db)
    declared_manifest(db)
    addons_reviews.submit_review(db, ACTOR, "REV-1", "ADD-ROUTE-V1", "2027-02-01")
    addons_reviews.start_review(db, SECOND, "REV-1")
    for criterion in CRITERIA:
        addons_reviews.record_check(
            db,
            SECOND,
            "REV-1",
            criterion,
            "pass",
            f"{criterion} evidence",
            "2027-02-03",
        )
    addons_reviews.decide_review(db, SECOND, "REV-1", "approved", "2027-02-05")


def published_listing(db: Database) -> None:
    api_versions(db)
    approved_version(db)
    addons_listings.set_listing_status(db, ACTOR, "ADD-ROUTE", "published")


def installed(db: Database) -> None:
    published_listing(db)
    addons_installs.add_installation(
        db,
        ACTOR,
        "INS-1",
        "ADD-ROUTE-V1",
        "API-21",
        "TEN-HOSP",
        "north",
        "2027-02-10",
        seats=5,
    )


def metered(db: Database) -> None:
    installed(db)
    addons_metering.record_usage(
        db,
        ACTOR,
        "USE-1",
        "INS-1",
        "2027-03-01",
        "2027-03-31",
        12_500,
        10_000,
        2,
    )
    addons_metering.close_usage(db, ACTOR, "USE-1", "2027-04-01")


def addons_world(db: Database) -> None:
    metered(db)
    addons_revenue.prepare_settlement(
        db,
        ACTOR,
        "SET-1",
        "ADD-ROUTE",
        "2027-03-01",
        "2027-03-31",
        100_000,
        refunds_cents=1000,
    )
    addons_revenue.approve_settlement(db, SECOND, "SET-1", "2027-04-02")
    addons_revenue.pay_settlement(db, ACTOR, "SET-1", "2027-04-05")
