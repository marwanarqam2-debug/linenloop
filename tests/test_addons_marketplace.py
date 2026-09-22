"""Marketplace listings, versions and sandbox manifests."""

from __future__ import annotations

import pytest

from addons_seed import RISK_BPS, SECOND, declared_manifest, draft_listing
from conftest import ACTOR
from linenloop import (
    addons_listings,
    addons_manifests,
    addons_permissions,
    addons_versions,
)
from linenloop.addons_common import breaking_between, parse_semver, split_cents
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_listing_pricing_shapes_are_exact(db: Database) -> None:
    draft_listing(db)
    listing = addons_listings.get_listing(db, "ADD-ROUTE")
    assert listing["pricing_model"] == "subscription"
    assert listing["price_cents"] == 4900
    assert listing["period_months"] == 12
    assert listing["status"] == "draft"
    with pytest.raises(ValidationError):
        addons_listings.add_listing(
            db,
            ACTOR,
            "ADD-FREE",
            "Free thing",
            "PUB-X",
            "reporting",
            pricing_model="free",
            price_cents=100,
        )
    with pytest.raises(ValidationError):
        addons_listings.add_listing(
            db,
            ACTOR,
            "ADD-SUB",
            "Sub thing",
            "PUB-X",
            "reporting",
            pricing_model="subscription",
            price_cents=100,
            period_months=0,
        )
    with pytest.raises(ValidationError):
        addons_listings.add_listing(db, ACTOR, "ADD-CAT", "Odd thing", "PUB-X", "telepathy")


def test_publish_needs_approved_version_and_manifest(db: Database) -> None:
    draft_listing(db)
    with pytest.raises(ConflictError):
        addons_listings.set_listing_status(db, ACTOR, "ADD-ROUTE", "published")
    declared_manifest(db)
    # Manifest alone is not enough: review has not approved.
    with pytest.raises(ConflictError):
        addons_listings.set_listing_status(db, ACTOR, "ADD-ROUTE", "published")


def test_semver_ordering_and_breaking_rules() -> None:
    assert parse_semver("1.10.0") > parse_semver("1.2.9")
    assert breaking_between((1, 2, 0), (2, 0, 0)) is True
    assert breaking_between((1, 2, 0), (1, 3, 0)) is False
    assert breaking_between((0, 2, 1), (0, 3, 0)) is True
    assert breaking_between((0, 2, 1), (0, 2, 9)) is False
    with pytest.raises(ValidationError):
        parse_semver("1.2")
    with pytest.raises(ValidationError):
        parse_semver("v1.2.3")
    with pytest.raises(ValidationError):
        parse_semver("1.02.3")


def test_version_compat_range_must_be_possible(db: Database) -> None:
    draft_listing(db)
    version = addons_versions.get_version(db, "ADD-ROUTE-V1")
    assert version["api_min"] == "2.0"
    assert version["api_max"] == "2.1"
    with pytest.raises(ValidationError):
        addons_versions.add_version(
            db,
            ACTOR,
            "ADD-ROUTE-V2",
            "ADD-ROUTE",
            "1.3.0",
            "More.",
            "2.1",
            "2.0",
        )
    with pytest.raises(ConflictError):
        addons_versions.add_version(
            db,
            ACTOR,
            "ADD-ROUTE-V3",
            "ADD-ROUTE",
            "1.2.0",
            "Again.",
            "2.0",
            "2.1",
        )


def test_manifest_risk_scores_exactly(db: Database) -> None:
    draft_listing(db)
    declared_manifest(db)
    manifest = addons_manifests.get_manifest(db, "MAN-1")
    assert manifest["risk_bps"] == RISK_BPS
    assert manifest["ceiling_bps"] == 5500
    assert manifest["risk_band"] == "elevated"
    assert manifest["status"] == "approved"
    assert len(manifest["permissions"]) == 4
    with pytest.raises(StateError):
        addons_permissions.add_capability(db, ACTOR, "MAN-1", "notifications")


def test_manifest_ceiling_and_allowlist_refuse(db: Database) -> None:
    addons_listings.add_listing(db, ACTOR, "ADD-SMALL", "Small", "PUB-X", "reporting")
    addons_versions.add_version(
        db, ACTOR, "ADD-SMALL-V1", "ADD-SMALL", "0.1.0", "First.", "2.0", "2.1"
    )
    # Community tier: no egress at all.
    with pytest.raises(ConflictError):
        addons_manifests.declare_manifest(
            db,
            ACTOR,
            "MAN-S",
            "ADD-SMALL-V1",
            network_egress=True,
            egress_host_count=1,
        )
    addons_manifests.declare_manifest(db, ACTOR, "MAN-S", "ADD-SMALL-V1")
    with pytest.raises(ValidationError):
        addons_permissions.add_capability(db, ACTOR, "MAN-S", "teleport")
    addons_permissions.add_capability(db, ACTOR, "MAN-S", "external_sync")
    # 1800 + 1200 webhooks would breach the 2500 community ceiling.
    with pytest.raises(ConflictError):
        addons_permissions.add_capability(db, ACTOR, "MAN-S", "webhooks")
    # One write scope allowed, the second breaches the count ceiling.
    addons_permissions.add_scope(db, ACTOR, "MAN-S", "orders", "read")
    manifest = addons_permissions.add_scope(db, ACTOR, "MAN-S", "orders", "write")
    assert manifest["risk_bps"] == 1800 + 700
    with pytest.raises(ConflictError):
        addons_permissions.add_scope(db, ACTOR, "MAN-S", "invoices", "write")


def test_manifest_decision_is_second_person(db: Database) -> None:
    draft_listing(db)
    addons_manifests.declare_manifest(db, ACTOR, "MAN-1", "ADD-ROUTE-V1")
    with pytest.raises(ConflictError):
        addons_permissions.decide_manifest(db, SECOND, "MAN-1", "approved", "2027-01-20")
    addons_permissions.add_capability(db, ACTOR, "MAN-1", "read_reports")
    with pytest.raises(ConflictError):
        addons_permissions.decide_manifest(db, ACTOR, "MAN-1", "approved", "2027-01-20")
    manifest = addons_permissions.decide_manifest(db, SECOND, "MAN-1", "rejected", "2027-01-21")
    assert manifest["status"] == "rejected"
    assert manifest["approved_by"] == ""


def test_split_cents_reconciles_on_odd_amounts() -> None:
    assert split_cents(99_000, 7000) == (69_300, 29_700)
    publisher, platform = split_cents(101, 3333)
    assert (publisher, platform) == (34, 67)
    assert publisher + platform == 101
    assert split_cents(0, 7000) == (0, 0)
    with pytest.raises(ValidationError):
        split_cents(100, 10_001)


def test_draft_reprice_and_published_freeze(db: Database) -> None:
    draft_listing(db)
    listing = addons_listings.set_listing_pricing(db, ACTOR, "ADD-ROUTE", "one_off", 12_000)
    assert listing["pricing_model"] == "one_off"
    assert listing["price_cents"] == 12_000
    assert listing["period_months"] == 0


def test_published_listing_cannot_reprice(db: Database) -> None:
    from addons_seed import published_listing

    published_listing(db)
    with pytest.raises(StateError):
        addons_listings.set_listing_pricing(db, ACTOR, "ADD-ROUTE", "one_off", 12_000)
    detail = addons_listings.listing_detail(db, "ADD-ROUTE")
    assert detail["current_version"] == "1.2.0"
    assert len(detail["versions"]) == 1
