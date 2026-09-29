"""Doctor checks for the addons round.

Failures are broken invariants the domain enforces on write --
listings whose pricing shape contradicts its numbers or that
publish without an approved version and manifest, versions whose
semver text disagrees with its integers or whose compatibility
range is reversed, API versions whose deprecation notice is
shorter than policy promised, changes whose classification
contradicts their kind, reviews approved without a complete
passing checklist or by their submitter, manifests whose risk
score does not recompute from their permissions or that stand
approved above their tier ceiling, installations enabled on
unapproved versions or sunset APIs, usage whose overage does not
recompute, and settlements whose split does not reconcile to the
cent. Warnings are states an operator should clear: draft
listings, open reviews, draft manifests, deprecated APIs, open
metering, unpaid settlements and suspended versions.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import CountCheckSpec, fail, run_count_checks, warn

_CHECKS: tuple[CountCheckSpec, ...] = (
    fail(
        "addons_listings",
        "addons_listing_terms",
        "SELECT COUNT(*) AS n FROM addons_listings l"
        " WHERE l.category NOT IN ('reporting', 'scheduling', 'billing',"
        "  'inventory', 'quality', 'integration', 'automation', 'compliance')"
        " OR l.tier NOT IN ('community', 'verified', 'partner')"
        " OR l.pricing_model NOT IN ('free', 'one_off', 'subscription')"
        " OR l.price_cents < 0 OR l.period_months < 0 OR l.period_months > 36"
        " OR l.publisher_bps < 0 OR l.publisher_bps > 10000"
        " OR (l.pricing_model = 'free'"
        "     AND (l.price_cents <> 0 OR l.period_months <> 0))"
        " OR (l.pricing_model = 'one_off'"
        "     AND (l.price_cents <= 0 OR l.period_months <> 0))"
        " OR (l.pricing_model = 'subscription'"
        "     AND (l.price_cents <= 0 OR l.period_months < 1))"
        " OR (l.status = 'published' AND (l.current_version = ''"
        "     OR NOT EXISTS (SELECT 1 FROM addons_listing_versions ver"
        "       JOIN addons_manifests m ON m.version_id = ver.id"
        "       WHERE ver.listing_id = l.id AND ver.status = 'approved'"
        "         AND m.status = 'approved')))",
        "listings carry possible pricing and publish on approved work",
        "{n} listing(s) with impossible terms or publication",
    ),
    fail(
        "addons_listing_versions",
        "addons_version_terms",
        "SELECT COUNT(*) AS n FROM addons_listing_versions"
        " WHERE major < 0 OR minor < 0 OR patch < 0"
        " OR semver <> major || '.' || minor || '.' || patch"
        " OR api_min_major > api_max_major"
        " OR (api_min_major = api_max_major AND api_min_minor > api_max_minor)"
        " OR status NOT IN ('draft', 'in_review', 'approved', 'rejected',"
        "  'suspended')"
        " OR (status = 'in_review' AND submitted_by = '')",
        "versions carry exact semvers and possible compat ranges",
        "{n} listing version(s) with impossible terms",
    ),
    fail(
        "addons_api_versions",
        "addons_api_lifecycle",
        "SELECT COUNT(*) AS n FROM addons_api_versions"
        " WHERE major < 0 OR minor < 0 OR min_notice_days < 1"
        " OR status NOT IN ('preview', 'stable', 'deprecated', 'sunset')"
        " OR (status IN ('deprecated', 'sunset') AND (deprecated_on = ''"
        "     OR sunset_on = '' OR notice = ''"
        "     OR julianday(sunset_on) - julianday(deprecated_on)"
        "        < min_notice_days))"
        " OR (status IN ('preview', 'stable') AND deprecated_on <> '')",
        "api versions deprecate with the promised minimum notice",
        "{n} api version(s) whose lifecycle does not reconcile",
    ),
    fail(
        "addons_api_changes",
        "addons_change_classification",
        "SELECT COUNT(*) AS n FROM addons_api_changes"
        " WHERE kind NOT IN ('added', 'changed', 'removed', 'deprecated')"
        " OR classification NOT IN ('breaking', 'additive', 'non_breaking')"
        " OR (kind = 'added' AND classification <> 'additive')"
        " OR (kind IN ('changed', 'removed')"
        "     AND classification <> 'breaking')"
        " OR (kind = 'deprecated' AND classification <> 'non_breaking')"
        " OR ((classification = 'breaking' OR kind = 'deprecated')"
        "     AND migration_note = '')",
        "api changes classify honestly with migration notes",
        "{n} api change(s) with impossible classification",
    ),
    fail(
        "addons_reviews",
        "addons_review_decision",
        "SELECT COUNT(*) AS n FROM addons_reviews r"
        " WHERE r.status NOT IN ('submitted', 'in_review', 'approved',"
        "  'rejected', 'suspended')"
        " OR (r.reviewer <> ''"
        "     AND LOWER(r.reviewer) = LOWER(r.submitted_by))"
        " OR (r.status IN ('approved', 'rejected', 'suspended')"
        "     AND (r.decided_by = '' OR r.decided_on = ''"
        "          OR r.decided_on < r.submitted_on"
        "          OR LOWER(r.decided_by) = LOWER(r.submitted_by)))"
        " OR (r.status = 'approved' AND ("
        "     (SELECT COUNT(*) FROM addons_review_checks c"
        "      WHERE c.review_id = r.id) <> 8"
        "     OR EXISTS (SELECT 1 FROM addons_review_checks c"
        "       WHERE c.review_id = r.id AND c.verdict = 'fail')"
        "     OR EXISTS (SELECT 1 FROM addons_review_checks c"
        "       WHERE c.review_id = r.id"
        "         AND c.criterion IN ('security', 'privacy', 'sandbox',"
        "          'compatibility') AND c.verdict <> 'pass')"
        "     OR NOT EXISTS (SELECT 1 FROM addons_manifests m"
        "       WHERE m.version_id = r.version_id"
        "         AND m.status = 'approved')))",
        "reviews approve second-person behind a passing checklist",
        "{n} review(s) whose decision does not reconcile",
    ),
    fail(
        "addons_review_checks",
        "addons_check_terms",
        "SELECT COUNT(*) AS n FROM addons_review_checks"
        " WHERE criterion NOT IN ('security', 'privacy', 'sandbox',"
        "  'compatibility', 'documentation', 'support', 'pricing_clarity',"
        "  'accessibility')"
        " OR verdict NOT IN ('pass', 'fail', 'na')"
        " OR (criterion IN ('security', 'privacy', 'sandbox',"
        "      'compatibility') AND verdict = 'na')",
        "checklist rows judge known criteria honestly",
        "{n} review check(s) with impossible terms",
    ),
    fail(
        "addons_manifests",
        "addons_manifest_risk",
        "SELECT COUNT(*) AS n FROM addons_manifests m"
        " JOIN addons_listing_versions ver ON ver.id = m.version_id"
        " JOIN addons_listings l ON l.id = ver.listing_id"
        " WHERE m.status NOT IN ('draft', 'approved', 'rejected')"
        " OR m.network_egress NOT IN (0, 1)"
        " OR (m.network_egress = 1 AND m.egress_host_count < 1)"
        " OR (m.network_egress = 0 AND m.egress_host_count <> 0)"
        " OR (l.tier = 'community' AND m.network_egress = 1)"
        " OR m.risk_bps <> (CASE WHEN m.network_egress = 1 THEN 1500 ELSE 0 END)"
        "   + (SELECT COALESCE(SUM(CASE"
        "       WHEN p.kind = 'capability' THEN CASE p.name"
        "         WHEN 'read_reports' THEN 300 WHEN 'custom_fields' THEN 500"
        "         WHEN 'notifications' THEN 600 WHEN 'scheduled_jobs' THEN 900"
        "         WHEN 'webhooks' THEN 1200 WHEN 'file_export' THEN 1400"
        "         WHEN 'billing_hooks' THEN 1600"
        "         WHEN 'external_sync' THEN 1800 WHEN 'bulk_import' THEN 2000"
        "         WHEN 'raw_queries' THEN 3000 ELSE 0 END"
        "       WHEN p.access = 'write' THEN 700 ELSE 200 END), 0)"
        "      FROM addons_permissions p WHERE p.manifest_id = m.id)"
        " OR m.risk_bps > CASE l.tier WHEN 'community' THEN 2500"
        "     WHEN 'verified' THEN 5500 ELSE 8500 END"
        " OR (m.status = 'approved' AND (m.approved_by = ''"
        "     OR m.approved_on = ''"
        "     OR LOWER(m.approved_by) = LOWER(m.declared_by)"
        "     OR NOT EXISTS (SELECT 1 FROM addons_permissions p"
        "       WHERE p.manifest_id = m.id)))",
        "manifests score exactly and stand within tier ceilings",
        "{n} manifest(s) whose risk or approval does not reconcile",
    ),
    fail(
        "addons_permissions",
        "addons_permission_terms",
        "SELECT COUNT(*) AS n FROM addons_permissions"
        " WHERE kind NOT IN ('capability', 'scope')"
        " OR (kind = 'capability' AND (access <> 'use' OR entity_kind <> ''"
        "     OR name NOT IN ('read_reports', 'custom_fields',"
        "      'notifications', 'scheduled_jobs', 'webhooks', 'file_export',"
        "      'billing_hooks', 'external_sync', 'bulk_import',"
        "      'raw_queries')))"
        " OR (kind = 'scope' AND (access NOT IN ('read', 'write')"
        "     OR entity_kind NOT IN ('customers', 'contracts', 'orders',"
        "      'inventory', 'invoices', 'staff', 'sites', 'audit')"
        "     OR name <> entity_kind))",
        "permissions declare only allowlisted powers and scopes",
        "{n} permission row(s) with impossible terms",
    ),
    fail(
        "addons_installations",
        "addons_installation_terms",
        "SELECT COUNT(*) AS n FROM addons_installations i"
        " JOIN addons_listing_versions ver ON ver.id = i.version_id"
        " JOIN addons_listings l ON l.id = i.listing_id"
        " JOIN addons_api_versions a ON a.id = i.api_version_id"
        " WHERE i.status NOT IN ('enabled', 'disabled', 'uninstalled')"
        " OR i.seats < 1 OR ver.listing_id <> i.listing_id"
        " OR (i.status = 'enabled' AND ("
        "     ver.status NOT IN ('approved', 'suspended')"
        "     OR a.status = 'sunset' OR l.status = 'retired'"
        "     OR a.major < ver.api_min_major"
        "     OR (a.major = ver.api_min_major AND a.minor < ver.api_min_minor)"
        "     OR a.major > ver.api_max_major"
        "     OR (a.major = ver.api_max_major"
        "         AND a.minor > ver.api_max_minor)))",
        "installations pin compatible approved versions",
        "{n} installation(s) with impossible pins",
    ),
    fail(
        "addons_usage",
        "addons_usage_overage",
        "SELECT COUNT(*) AS n FROM addons_usage"
        " WHERE period_end < period_start OR calls < 0"
        " OR included_calls < 0 OR unit_price_cents < 0"
        " OR overage_calls <> MAX(calls - included_calls, 0)"
        " OR overage_cents <> overage_calls * unit_price_cents"
        " OR status NOT IN ('open', 'closed')"
        " OR (status = 'closed' AND (closed_on = ''"
        "     OR closed_on < period_end))"
        " OR (status = 'open' AND closed_on <> '')",
        "usage overage recomputes exactly from counted calls",
        "{n} usage period(s) whose overage does not reconcile",
    ),
    fail(
        "addons_revenue",
        "addons_revenue_split",
        "SELECT COUNT(*) AS n FROM addons_revenue"
        " WHERE period_end < period_start OR gross_cents < 0"
        " OR refunds_cents < 0 OR refunds_cents > gross_cents"
        " OR net_cents <> gross_cents - refunds_cents"
        " OR publisher_bps < 0 OR publisher_bps > 10000"
        " OR publisher_cents <> (2 * net_cents * publisher_bps + 10000) / 20000"
        " OR platform_cents <> net_cents - publisher_cents"
        " OR status NOT IN ('draft', 'approved', 'paid')"
        " OR (status IN ('approved', 'paid') AND (approved_by = ''"
        "     OR approved_on = '' OR approved_on < period_end"
        "     OR LOWER(approved_by) = LOWER(prepared_by)))"
        " OR (status = 'paid' AND (paid_on = '' OR paid_on < approved_on))"
        " OR (status = 'draft' AND approved_by <> '')",
        "settlements split net receipts to the exact cent",
        "{n} settlement(s) whose split does not reconcile",
    ),
    warn(
        "addons_listings",
        "addons_listings_draft",
        "SELECT COUNT(*) AS n FROM addons_listings WHERE status = 'draft'",
        "no listings left in draft",
        "{n} listing(s) left in draft",
    ),
    warn(
        "addons_reviews",
        "addons_reviews_open",
        "SELECT COUNT(*) AS n FROM addons_reviews WHERE status IN ('submitted', 'in_review')",
        "no reviews awaiting a decision",
        "{n} review(s) awaiting a decision",
    ),
    warn(
        "addons_manifests",
        "addons_manifests_draft",
        "SELECT COUNT(*) AS n FROM addons_manifests WHERE status = 'draft'",
        "no manifests awaiting a decision",
        "{n} manifest(s) awaiting a decision",
    ),
    warn(
        "addons_api_versions",
        "addons_apis_deprecated",
        "SELECT COUNT(*) AS n FROM addons_api_versions WHERE status = 'deprecated'",
        "no api versions deprecated",
        "{n} api version(s) deprecated",
    ),
    warn(
        "addons_usage",
        "addons_usage_open",
        "SELECT COUNT(*) AS n FROM addons_usage WHERE status = 'open'",
        "no usage periods still open",
        "{n} usage period(s) still open",
    ),
    warn(
        "addons_revenue",
        "addons_revenue_unpaid",
        "SELECT COUNT(*) AS n FROM addons_revenue WHERE status = 'approved'",
        "no approved settlements unpaid",
        "{n} approved settlement(s) unpaid",
    ),
    warn(
        "addons_listing_versions",
        "addons_versions_suspended",
        "SELECT COUNT(*) AS n FROM addons_listing_versions WHERE status = 'suspended'",
        "no listing versions suspended",
        "{n} listing version(s) suspended",
    ),
)


def addons_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    return run_count_checks(db, table_set, _CHECKS)
