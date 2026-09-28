"""Addons operations leaves: installs, API registry, money, reports.

Shares the ``addons`` group registered in
:mod:`linenloop.cli.addons`. Exit 1 is the negative answer:
exposure found, an overview that is not ready. Money flags are
decimal amounts parsed exactly to integer cents; call counts and
seats are exact integers. Breaking upgrades carry an explicit
acknowledgement flag, deprecation carries its notice and sunset
date, and every decision date is a flag, never the clock.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    addons_api,
    addons_changes,
    addons_installs,
    addons_metering,
    addons_overview,
    addons_reports,
    addons_revenue,
)
from linenloop.cli import common as c

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ins, api, ch = addons_installs, addons_api, addons_changes
met, rev, rp, ov = addons_metering, addons_revenue, addons_reports, addons_overview


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "install-add": (
                "install an approved version for a tenant site, pinned",
                call(
                    ins.add_installation,
                    "code",
                    "version",
                    "api",
                    "tenant",
                    "site",
                    "on",
                    actor=True,
                    kw={"seats": "seats"},
                ),
                c.spec("code! version! api! tenant! site! on! seats:int=1"),
            ),
            "install-list": (
                "installations by status, listing and tenant",
                call(ins.list_installations, "status", "listing", "tenant", "limit"),
                c.spec("status listing tenant @limit"),
            ),
            "install-move": (
                "enable, disable or uninstall an installation",
                call(
                    ins.move_installation,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on"},
                ),
                c.spec("=code status! on:default="),
            ),
            "install-version": (
                "upgrade or downgrade the pinned version (semver rules)",
                call(
                    ins.change_installation_version,
                    "code",
                    "version",
                    "on",
                    "acknowledge_breaking",
                    actor=True,
                ),
                c.spec("=code version! on! acknowledge-breaking:flag"),
            ),
            "api-add": (
                "register a platform API version in preview",
                call(
                    api.add_api_version,
                    "code",
                    "version",
                    "released_on",
                    actor=True,
                    kw={"min_notice_days": "min_notice_days"},
                ),
                c.spec("code! version! released-on! min-notice-days:int=180"),
            ),
            "api-list": (
                "platform API versions by lifecycle status",
                call(api.list_api_versions, "status", "limit"),
                c.spec("status @limit"),
            ),
            "api-move": (
                "stabilise, deprecate (notice + sunset) or sunset an API",
                call(
                    api.move_api_version,
                    "code",
                    "status",
                    "on",
                    actor=True,
                    kw={"sunset_on": "sunset_on", "notice": "notice"},
                ),
                c.spec("=code status! on! sunset-on:default= notice:default="),
            ),
            "change-add": (
                "record a classified API change with migration note",
                call(
                    ch.add_api_change,
                    "code",
                    "api",
                    "kind",
                    "surface",
                    "summary",
                    "recorded_on",
                    actor=True,
                    kw={
                        "classification": "classification",
                        "migration_note": "migration_note",
                    },
                ),
                c.spec(
                    "code! api! kind! surface! summary! recorded-on!",
                    "classification:default= migration-note:default=",
                ),
            ),
            "change-list": (
                "API changes by version, classification and kind",
                call(ch.list_api_changes, "api", "classification", "kind", "limit"),
                c.spec("api classification kind @limit"),
            ),
            "compat-matrix": (
                "listing versions against every API version, covered or not",
                call(rp.compatibility_matrix),
                c.spec(),
            ),
            "usage-record": (
                "open a metering period with exact calls and overage price",
                call(
                    met.record_usage,
                    "code",
                    "installation",
                    "period_start",
                    "period_end",
                    "calls",
                    "included_calls",
                    "unit_price",
                    actor=True,
                    money=("unit_price",),
                ),
                c.spec(
                    "code! installation! period-start! period-end!",
                    "calls:int! included-calls:int! unit-price!",
                ),
            ),
            "usage-add-calls": (
                "add counted calls to an open metering period",
                call(met.add_calls, "code", "extra_calls", actor=True),
                c.spec("=code extra-calls:int!"),
            ),
            "usage-close": (
                "close a metering period on or after its end",
                call(met.close_usage, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "revenue-prepare": (
                "prepare a revenue-share settlement, split to the cent",
                call(
                    rev.prepare_settlement,
                    "code",
                    "listing",
                    "period_start",
                    "period_end",
                    "gross",
                    "refunds",
                    actor=True,
                    money=("gross", "refunds"),
                ),
                c.spec(
                    "code! listing! period-start! period-end!",
                    "gross! refunds:default=0",
                ),
            ),
            "revenue-approve": (
                "approve a settlement (second person)",
                call(rev.approve_settlement, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "revenue-pay": (
                "pay an approved settlement to the publisher",
                call(rev.pay_settlement, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "revenue-list": (
                "settlements by listing and status",
                call(rev.list_settlements, "listing", "status", "limit"),
                c.spec("listing status @limit"),
            ),
            "report-marketplace": (
                "listings, installs and paid revenue by category or tier",
                call(rp.marketplace_report, "group_by"),
                c.spec("group-by:default=category"),
            ),
            "report-risk": (
                "approved manifests by risk score against tier ceilings",
                call(rp.risk_report, "min_risk_bps"),
                c.spec("min-risk-bps:int=0"),
            ),
            "report-exposure": (
                "enabled installs on suspended versions or dying APIs (exit 1)",
                call(rp.exposure_report, negative_rows=True),
                c.spec(),
            ),
            "overview": (
                "addons readiness digest (exit 1 when not ready)",
                call(
                    ov.addons_overview,
                    "as_of",
                    "window_days",
                    negative_unless_key="ready",
                ),
                c.spec("as-of! window-days:int=90"),
            ),
        },
    )
