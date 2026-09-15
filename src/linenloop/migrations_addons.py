"""Schema migration v78: platform II -- the addons marketplace.

The plugin runtime runs extensions and the HTTP API serves them;
this round governs what may be listed, installed and charged for,
and executes no extension code. Marketplace listings carry a
publisher, category, trust tier and exact integer-cent pricing
(free, one-off or subscription). Listing versions are semantic
versions with a changelog and an inclusive compatibility range
against platform API versions. Reviews move submitted, in review,
approved, rejected or suspended behind a checklist and a
second-person decision. Sandbox manifests declare capabilities
from a closed allowlist and read/write data scopes per entity
kind, with network egress flags and a risk score in basis points
measured against a policy ceiling per tier. Installations pin a
version per tenant and site. The API registry runs preview,
stable, deprecated and sunset with minimum deprecation notice,
and every API change is classified breaking, additive or
non-breaking. Usage metering counts calls exactly with overage
pricing, and revenue-share splits reconcile publisher and
platform shares to the cent.

Money stays integer USD cents, ratios are basis points, versions
are integer columns beside their text, and no REAL column exists
anywhere in the round. Publisher, tenant and site references are
coded strings validated in the domain.
"""

from __future__ import annotations

ADDONS_MIGRATIONS: tuple[tuple[int, str], ...] = (
    (
        78,
        """
        CREATE TABLE addons_api_versions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            major INTEGER NOT NULL,
            minor INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'preview',
            released_on TEXT NOT NULL,
            deprecated_on TEXT NOT NULL DEFAULT '',
            sunset_on TEXT NOT NULL DEFAULT '',
            min_notice_days INTEGER NOT NULL DEFAULT 180,
            notice TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (major, minor)
        );
        CREATE INDEX idx_addons_api_status
            ON addons_api_versions(status, major, minor);
        CREATE TABLE addons_listings (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            publisher TEXT NOT NULL,
            category TEXT NOT NULL,
            tier TEXT NOT NULL DEFAULT 'community',
            pricing_model TEXT NOT NULL DEFAULT 'free',
            price_cents INTEGER NOT NULL DEFAULT 0,
            period_months INTEGER NOT NULL DEFAULT 0,
            publisher_bps INTEGER NOT NULL DEFAULT 7000,
            status TEXT NOT NULL DEFAULT 'draft',
            current_version TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_addons_listings_status
            ON addons_listings(status, category, tier);
        CREATE TABLE addons_listing_versions (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            listing_id INTEGER NOT NULL REFERENCES addons_listings(id),
            semver TEXT NOT NULL,
            major INTEGER NOT NULL,
            minor INTEGER NOT NULL,
            patch INTEGER NOT NULL,
            changelog TEXT NOT NULL,
            api_min_major INTEGER NOT NULL,
            api_min_minor INTEGER NOT NULL,
            api_max_major INTEGER NOT NULL,
            api_max_minor INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'draft',
            submitted_by TEXT NOT NULL DEFAULT '',
            submitted_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (listing_id, semver)
        );
        CREATE INDEX idx_addons_versions_listing
            ON addons_listing_versions(listing_id, status, major, minor, patch);
        CREATE TABLE addons_api_changes (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            api_version_id INTEGER NOT NULL REFERENCES addons_api_versions(id),
            kind TEXT NOT NULL,
            classification TEXT NOT NULL,
            surface TEXT NOT NULL,
            summary TEXT NOT NULL,
            migration_note TEXT NOT NULL DEFAULT '',
            recorded_on TEXT NOT NULL,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_addons_changes_api
            ON addons_api_changes(api_version_id, classification, kind);
        CREATE TABLE addons_reviews (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            version_id INTEGER NOT NULL REFERENCES addons_listing_versions(id),
            status TEXT NOT NULL DEFAULT 'submitted',
            submitted_by TEXT NOT NULL,
            submitted_on TEXT NOT NULL,
            reviewer TEXT NOT NULL DEFAULT '',
            decided_by TEXT NOT NULL DEFAULT '',
            decided_on TEXT NOT NULL DEFAULT '',
            decision_note TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_addons_reviews_version
            ON addons_reviews(version_id, status, submitted_on);
        CREATE TABLE addons_review_checks (
            id INTEGER PRIMARY KEY,
            review_id INTEGER NOT NULL REFERENCES addons_reviews(id),
            criterion TEXT NOT NULL,
            verdict TEXT NOT NULL,
            evidence TEXT NOT NULL,
            checked_by TEXT NOT NULL,
            checked_on TEXT NOT NULL,
            UNIQUE (review_id, criterion)
        );
        CREATE INDEX idx_addons_checks_review
            ON addons_review_checks(review_id, criterion);
        CREATE TABLE addons_manifests (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            version_id INTEGER NOT NULL UNIQUE
                REFERENCES addons_listing_versions(id),
            status TEXT NOT NULL DEFAULT 'draft',
            network_egress INTEGER NOT NULL DEFAULT 0,
            egress_host_count INTEGER NOT NULL DEFAULT 0,
            risk_bps INTEGER NOT NULL DEFAULT 0,
            declared_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX idx_addons_manifests_status
            ON addons_manifests(status, risk_bps);
        CREATE TABLE addons_permissions (
            id INTEGER PRIMARY KEY,
            manifest_id INTEGER NOT NULL REFERENCES addons_manifests(id),
            kind TEXT NOT NULL,
            name TEXT NOT NULL,
            access TEXT NOT NULL DEFAULT 'use',
            entity_kind TEXT NOT NULL DEFAULT '',
            UNIQUE (manifest_id, kind, name, entity_kind)
        );
        CREATE INDEX idx_addons_permissions_manifest
            ON addons_permissions(manifest_id, kind, name);
        CREATE TABLE addons_installations (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            listing_id INTEGER NOT NULL REFERENCES addons_listings(id),
            version_id INTEGER NOT NULL REFERENCES addons_listing_versions(id),
            api_version_id INTEGER NOT NULL REFERENCES addons_api_versions(id),
            tenant TEXT NOT NULL,
            site TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'enabled',
            installed_on TEXT NOT NULL,
            installed_by TEXT NOT NULL,
            seats INTEGER NOT NULL DEFAULT 1,
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (tenant, site, listing_id)
        );
        CREATE INDEX idx_addons_installs_listing
            ON addons_installations(listing_id, status, tenant);
        CREATE TABLE addons_usage (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            installation_id INTEGER NOT NULL REFERENCES addons_installations(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            calls INTEGER NOT NULL DEFAULT 0,
            included_calls INTEGER NOT NULL DEFAULT 0,
            unit_price_cents INTEGER NOT NULL DEFAULT 0,
            overage_calls INTEGER NOT NULL DEFAULT 0,
            overage_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'open',
            closed_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (installation_id, period_start, period_end)
        );
        CREATE INDEX idx_addons_usage_install
            ON addons_usage(installation_id, status, period_start);
        CREATE TABLE addons_revenue (
            id INTEGER PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            listing_id INTEGER NOT NULL REFERENCES addons_listings(id),
            period_start TEXT NOT NULL,
            period_end TEXT NOT NULL,
            gross_cents INTEGER NOT NULL DEFAULT 0,
            refunds_cents INTEGER NOT NULL DEFAULT 0,
            net_cents INTEGER NOT NULL DEFAULT 0,
            publisher_bps INTEGER NOT NULL,
            publisher_cents INTEGER NOT NULL DEFAULT 0,
            platform_cents INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            prepared_by TEXT NOT NULL,
            approved_by TEXT NOT NULL DEFAULT '',
            approved_on TEXT NOT NULL DEFAULT '',
            paid_on TEXT NOT NULL DEFAULT '',
            created_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (listing_id, period_start, period_end)
        );
        CREATE INDEX idx_addons_revenue_listing
            ON addons_revenue(listing_id, status, period_start);
        """,
    ),
)
