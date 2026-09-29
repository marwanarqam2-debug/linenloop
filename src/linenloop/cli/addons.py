"""Addons command group: marketplace, versions, review, sandbox.

Money is entered as decimal amounts and stored as integer cents;
risk and revenue shares are basis points. Dates decisions depend
on are explicit flags; nothing reads the clock. Exit 1 is the
negative answer: a rejected review or manifest, exposure found,
an overview not ready. Installations, the API registry, metering,
revenue, reports and the overview live in
:mod:`linenloop.cli.addons_ops`, sharing this group. Review and
manifest decisions are second-person acts, so the actor flag
matters on those leaves. Nothing here executes extension code;
this is the governance layer over the plugin runtime.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    addons_listings,
    addons_manifests,
    addons_moderation,
    addons_permissions,
    addons_reviews,
    addons_versions,
)
from linenloop.cli import common as c
from linenloop.cli.addons_ops import register_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
li, ve, rv = addons_listings, addons_versions, addons_reviews
mf, pm, md = addons_manifests, addons_permissions, addons_moderation


def _review_decide(db: Database, a: Args) -> Result:
    result = rv.decide_review(db, c.actor_from(a), a.code, a.decision, a.on, note=a.note or "")
    return result, 1 if result["status"] == "rejected" else 0


def _manifest_decide(db: Database, a: Args) -> Result:
    result = pm.decide_manifest(db, c.actor_from(a), a.code, a.decision, a.on)
    return result, 1 if result["status"] == "rejected" else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(groups, "addons", "plugin marketplace, sandbox governance and API versions")
    c.register_table(
        group,
        {
            "listing-add": (
                "catalogue a marketplace listing with exact pricing",
                call(
                    li.add_listing,
                    "code",
                    "title",
                    "publisher",
                    "category",
                    actor=True,
                    money_kw={"price_cents": ("price", "price")},
                    kw={
                        "tier": "tier",
                        "pricing_model": "pricing_model",
                        "period_months": "period_months",
                        "publisher_bps": "publisher_bps",
                        "summary": "summary",
                    },
                ),
                c.spec(
                    "code! title! publisher! category! tier:default=community",
                    "pricing-model:default=free price:default=0",
                    "period-months:int=0 publisher-bps:int=7000 summary:default=",
                ),
            ),
            "listing-list": (
                "listings by status, category, tier and publisher",
                call(li.list_listings, "status", "category", "tier", "publisher", "limit"),
                c.spec("status category tier publisher @limit"),
            ),
            "listing-show": (
                "one listing with versions, installs and paid revenue",
                call(li.listing_detail, "code"),
                c.spec("=code"),
            ),
            "listing-status": (
                "publish, suspend or retire a listing (guarded)",
                call(li.set_listing_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "version-add": (
                "draft a listing version with semver and API range",
                call(
                    ve.add_version,
                    "code",
                    "listing",
                    "semver",
                    "changelog",
                    "api_min",
                    "api_max",
                    actor=True,
                ),
                c.spec("code! listing! semver! changelog! api-min! api-max!"),
            ),
            "version-list": (
                "listing versions by listing and status",
                call(ve.list_versions, "listing", "status", "limit"),
                c.spec("listing status @limit"),
            ),
            "review-submit": (
                "submit a version into the review pipeline",
                call(rv.submit_review, "code", "version", "on", actor=True),
                c.spec("code! version! on!"),
            ),
            "review-start": (
                "take up a submitted review (not the submitter)",
                call(rv.start_review, "code", actor=True),
                c.spec("=code"),
            ),
            "review-check": (
                "judge one checklist criterion with evidence",
                call(
                    rv.record_check,
                    "code",
                    "criterion",
                    "verdict",
                    "evidence",
                    "on",
                    actor=True,
                ),
                c.spec("=code criterion! verdict! evidence! on!"),
            ),
            "review-decide": (
                "approve or reject a review (exit 1 when rejected)",
                _review_decide,
                c.spec("=code decision! on! note:default="),
            ),
            "review-list": (
                "reviews by pipeline status",
                call(rv.list_reviews, "status", "limit"),
                c.spec("status @limit"),
            ),
            "review-show": (
                "one review with its checklist judgements",
                call(rv.get_review, "code"),
                c.spec("=code"),
            ),
            "version-suspend": (
                "suspend an approved version, stopping new installs",
                call(md.suspend_version, "code", "on", "reason", actor=True),
                c.spec("=code on! reason!"),
            ),
            "manifest-declare": (
                "declare a version's sandbox permission manifest",
                call(
                    mf.declare_manifest,
                    "code",
                    "version",
                    "network_egress",
                    "egress_host_count",
                    actor=True,
                ),
                c.spec("code! version! network-egress:flag egress-host-count:int=0"),
            ),
            "manifest-capability": (
                "declare an allowlisted capability on a manifest",
                call(pm.add_capability, "manifest", "capability", actor=True),
                c.spec("manifest! capability!"),
            ),
            "manifest-scope": (
                "declare a read or write data scope on a manifest",
                call(pm.add_scope, "manifest", "entity_kind", "access", actor=True),
                c.spec("manifest! entity-kind! access!"),
            ),
            "manifest-decide": (
                "approve or reject a manifest (exit 1 when rejected)",
                _manifest_decide,
                c.spec("=code decision! on!"),
            ),
            "manifest-show": (
                "one manifest with permissions, risk and ceiling",
                call(mf.get_manifest, "code"),
                c.spec("=code"),
            ),
        },
    )
    register_ops(group)
