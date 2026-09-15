"""Addons tables. Composed into the snapshot spec (export v73).

Parents before children so import satisfies foreign keys: API
versions and listings first, then listing versions, API changes,
reviews with their checklist rows, manifests with permissions,
installations, usage metering and revenue splits. Every column
travels -- approval stamps, risk scores, compatibility bounds and
split amounts are the governance record a snapshot must keep.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "addons_api_versions": column_tuple(
        "id code major minor status released_on deprecated_on sunset_on "
        "min_notice_days notice created_by created_at"
    ),
    "addons_listings": column_tuple(
        "id code title publisher category tier pricing_model price_cents "
        "period_months publisher_bps status current_version summary "
        "created_by created_at"
    ),
    "addons_listing_versions": column_tuple(
        "id code listing_id semver major minor patch changelog api_min_major "
        "api_min_minor api_max_major api_max_minor status submitted_by "
        "submitted_on created_by created_at"
    ),
    "addons_api_changes": column_tuple(
        "id code api_version_id kind classification surface summary "
        "migration_note recorded_on created_by created_at"
    ),
    "addons_reviews": column_tuple(
        "id code version_id status submitted_by submitted_on reviewer "
        "decided_by decided_on decision_note created_by created_at"
    ),
    "addons_review_checks": column_tuple(
        "id review_id criterion verdict evidence checked_by checked_on"
    ),
    "addons_manifests": column_tuple(
        "id code version_id status network_egress egress_host_count risk_bps "
        "declared_by approved_by approved_on created_by created_at"
    ),
    "addons_permissions": column_tuple("id manifest_id kind name access entity_kind"),
    "addons_installations": column_tuple(
        "id code listing_id version_id api_version_id tenant site status "
        "installed_on installed_by seats created_by created_at"
    ),
    "addons_usage": column_tuple(
        "id code installation_id period_start period_end calls included_calls "
        "unit_price_cents overage_calls overage_cents status closed_on "
        "created_by created_at"
    ),
    "addons_revenue": column_tuple(
        "id code listing_id period_start period_end gross_cents refunds_cents "
        "net_cents publisher_bps publisher_cents platform_cents status "
        "prepared_by approved_by approved_on paid_on created_by created_at"
    ),
}
