"""Marketplace listings: publisher, category, tier, exact pricing.

A listing is the catalogue entry a tenant browses: who publishes
it, what it is for, how much trust the sandbox extends it, and
what it costs in exact integer cents. Pricing is one of three
shapes and the shape constrains the numbers -- free means zero
cents and no period, one-off means a positive price and no
period, subscription means a positive price over a stated number
of months -- so a listing can never advertise one shape and
charge another. The publisher revenue share is basis points,
recorded here and copied onto each settlement, so renegotiating
the share never rewrites a settled period.

Status runs draft, published, suspended, retired. Publishing is
not a bare status flip: it demands an approved version behind an
approved manifest, because the catalogue must not offer what
review has not passed. Suspending a published listing stops new
installations; existing ones are reported, not silently killed.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.addons_common import (
    CATEGORIES,
    PRICING_MODELS,
    TIERS,
    require_bps,
    require_cents,
    require_count,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    stamp,
)

LISTING_STATUSES = ("draft", "published", "suspended", "retired")
_LISTING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("published", "retired"),
    "published": ("suspended", "retired"),
    "suspended": ("published", "retired"),
    "retired": (),
}
_LISTING_SELECT = "SELECT x.* FROM addons_listings x"


def _check_pricing(model: str, price_cents: int, period_months: int) -> None:
    """The pricing shape constrains price and period exactly."""
    require_cents(price_cents, "price cents")
    require_count(period_months, "period months", 0, 36)
    if model == "free" and (price_cents != 0 or period_months != 0):
        raise ValidationError("a free listing carries zero price and no period")
    if model == "one_off" and (price_cents <= 0 or period_months != 0):
        raise ValidationError("a one-off listing needs a positive price and no period")
    if model == "subscription" and (price_cents <= 0 or period_months < 1):
        raise ValidationError("a subscription listing needs a positive price and a period")


@mutation
def add_listing(
    db: Database,
    actor: str,
    code: str,
    title: str,
    publisher: str,
    category: str,
    tier: str = "community",
    pricing_model: str = "free",
    price_cents: int = 0,
    period_months: int = 0,
    publisher_bps: int = 7000,
    summary: str = "",
) -> Row:
    """Catalogue a new listing in draft, pricing shape checked."""
    code = v.require_code(code, "listing code")
    model = v.require_choice(pricing_model, PRICING_MODELS, "pricing model")
    _check_pricing(model, price_cents, period_months)
    require_bps(publisher_bps, "publisher share basis points")
    # A free listing still splits usage overage revenue, so its
    # publisher share is meaningful and kept, not zeroed.
    create_coded(
        db,
        actor,
        "addons_listings",
        "addons_listing",
        "listing",
        {
            "code": code,
            "title": v.require_text(title, "listing title"),
            "publisher": v.require_code(publisher, "publisher code"),
            "category": v.require_choice(category, CATEGORIES, "category"),
            "tier": v.require_choice(tier, TIERS, "tier"),
            "pricing_model": model,
            "price_cents": price_cents,
            "period_months": period_months,
            "publisher_bps": publisher_bps,
            "summary": v.optional_text(summary, "summary", 500),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_listing(db, code)


def get_listing(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _LISTING_SELECT, code, "listing")


def list_listings(
    db: Database,
    status: str | None = None,
    category: str | None = None,
    tier: str | None = None,
    publisher: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, LISTING_STATUSES)
    cat = v.require_choice(category, CATEGORIES, "category") if category else None
    tr = v.require_choice(tier, TIERS, "tier") if tier else None
    pub = v.require_code(publisher, "publisher code") if publisher else None
    return list_select(
        db,
        _LISTING_SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.category", cat),
        ("x.tier", tr),
        ("x.publisher", pub),
    )


def listing_detail(db: Database, code: str) -> Row:
    """One listing with versions, installations and revenue totals."""
    listing = get_listing(db, code)
    listing["versions"] = db.query(
        "SELECT code, semver, status, api_min_major, api_min_minor,"
        " api_max_major, api_max_minor FROM addons_listing_versions"
        " WHERE listing_id = ? ORDER BY major, minor, patch",
        (listing["id"],),
    )
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM addons_installations i"
        "   WHERE i.listing_id = ? AND i.status = 'enabled') AS enabled_installs,"
        " (SELECT COUNT(*) FROM addons_installations i"
        "   WHERE i.listing_id = ?) AS total_installs,"
        " (SELECT COALESCE(SUM(publisher_cents), 0) FROM addons_revenue r"
        "   WHERE r.listing_id = ? AND r.status = 'paid') AS paid_publisher_cents",
        (listing["id"], listing["id"], listing["id"]),
    )
    if counts:
        listing.update(counts)
    return listing


def _publishable(db: Database, listing: Row) -> Row:
    """The approved version and manifest publishing stands on."""
    version = db.query_one(
        "SELECT ver.* FROM addons_listing_versions ver"
        " JOIN addons_manifests m ON m.version_id = ver.id"
        " WHERE ver.listing_id = ? AND ver.status = 'approved'"
        " AND m.status = 'approved'"
        " ORDER BY ver.major DESC, ver.minor DESC, ver.patch DESC LIMIT 1",
        (listing["id"],),
    )
    if version is None:
        raise ConflictError(
            f"listing {listing['code']} has no approved version with an"
            " approved manifest; review must pass before publishing"
        )
    return version


@mutation
def set_listing_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Publish, suspend or retire a listing, guards first.

    Publishing (including reinstating a suspended listing) re-checks
    for an approved version and manifest every time, and stamps the
    current version from the newest approved one. Retiring refuses
    while enabled installations remain, because tenants are running
    on the listing and retirement must be a migration, not a yank.
    """
    listing = get_listing(db, code)
    target = v.require_choice(status, LISTING_STATUSES, "status")
    extra: dict[str, object] = {}
    if target == "published":
        version = _publishable(db, listing)
        extra["current_version"] = str(version["semver"])
    if target == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM addons_installations"
            " WHERE listing_id = ? AND status = 'enabled'",
            (listing["id"],),
        )
        if live and int(live["n"]) > 0:
            raise StateError(
                f"listing {code} has {live['n']} enabled installation(s);"
                " disable or uninstall them before retiring"
            )
    move_status(
        db,
        actor,
        "addons_listings",
        "addons_listing",
        "listing",
        listing,
        target,
        _LISTING_TRANSITIONS,
        extra=extra,
    )
    return get_listing(db, code)


@mutation
def set_listing_pricing(
    db: Database,
    actor: str,
    code: str,
    pricing_model: str,
    price_cents: int,
    period_months: int = 0,
    publisher_bps: int | None = None,
) -> Row:
    """Reprice a draft listing; published pricing is a new version.

    Tenants installed against stated pricing, so a published
    listing's price cannot move under them. Drafts may be repriced
    freely, shape checks included, and the change is audited.
    """
    from linenloop.records import audit_row

    listing = get_listing(db, code)
    if listing["status"] != "draft":
        raise StateError(f"listing {code} is {listing['status']}; only draft listings reprice")
    model = v.require_choice(pricing_model, PRICING_MODELS, "pricing model")
    _check_pricing(model, price_cents, period_months)
    share = int(listing["publisher_bps"]) if publisher_bps is None else publisher_bps
    require_bps(share, "publisher share basis points")
    db.execute(
        "UPDATE addons_listings SET pricing_model = ?, price_cents = ?,"
        " period_months = ?, publisher_bps = ? WHERE id = ?",
        (model, price_cents, period_months, share, listing["id"]),
    )
    audit_row(
        db,
        actor,
        "addons_listing.reprice",
        "addons_listing",
        int(listing["id"]),
        {"code": code, "model": model, "price_cents": price_cents},
    )
    return get_listing(db, code)
