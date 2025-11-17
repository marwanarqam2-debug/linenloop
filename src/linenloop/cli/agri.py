"""Agri command group: holdings, cohorts, hygiene programmes.

Money flags are integer cents and rates basis points, named so
(``--unit-price-cents``, ``--replacement-bps``), because charges
must be reproducible to the cent from the command line. Exit 1 is
the negative answer: a hygiene programme not compliant on the day
asked, an audit that fails its threshold. Dates decisions depend
on are explicit flags; nothing reads the clock. Peak plans, soil
charges, accommodation and the overview live in
:mod:`linenloop.cli.agri_ops`, sharing this group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import agri_audits, agri_cohorts, agri_holdings, agri_hygiene, agri_issues
from linenloop.cli import common as c
from linenloop.cli.agri_ops import register_ops
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ho, co, hy, au = agri_holdings, agri_cohorts, agri_hygiene, agri_audits


def _audit(db: Database, a: Args) -> Result:
    result = au.record_audit(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.audited_on,
        a.checks_total,
        a.checks_passed,
        corrective_due_on=a.corrective_due_on or "",
    )
    return result, 1 if result["result"] == "fail" else 0


def register(groups: SubParsers) -> None:
    group = c.add_group(
        groups,
        "agri",
        "farm and food-production laundry: holdings, cohorts, hygiene, harvest peaks",
    )
    c.register_table(
        group,
        {
            "holding-add": (
                "draft a farm or food-factory holding",
                call(
                    ho.add_holding,
                    "code",
                    "name",
                    "customer",
                    "region",
                    "kind",
                    actor=True,
                ),
                c.spec("code! name! customer! region! kind!"),
            ),
            "holding-list": (
                "holdings by status and customer",
                call(ho.list_holdings, "status", "customer", "limit"),
                c.spec("status customer @limit"),
            ),
            "holding-status": (
                "activate, suspend, close or cancel a holding",
                call(ho.set_holding_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "site-add": (
                "add a site under an active holding",
                call(
                    ho.add_site,
                    "code",
                    "holding",
                    "name",
                    "kind",
                    "worker_capacity",
                    actor=True,
                    kw={"area_centihectares": "area_centihectares"},
                ),
                c.spec(
                    "code! holding! name! kind! worker-capacity:int!",
                    "area-centihectares:int=0",
                ),
            ),
            "site-list": (
                "sites by holding and status",
                call(ho.list_sites, "holding", "status", "limit"),
                c.spec("holding status @limit"),
            ),
            "site-status": (
                "suspend, reinstate or close a site",
                call(ho.set_site_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "cohort-add": (
                "plan a seasonal worker cohort at a site",
                call(
                    co.add_cohort,
                    "code",
                    "site",
                    "name",
                    "season",
                    "starts_on",
                    "ends_on",
                    "headcount",
                    actor=True,
                    kw={"sets_per_worker": "sets_per_worker"},
                ),
                c.spec(
                    "code! site! name! season! starts-on! ends-on!",
                    "headcount:int! sets-per-worker:int=1",
                ),
            ),
            "cohort-list": (
                "cohorts by site and status",
                call(co.list_cohorts, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "cohort-status": (
                "activate, complete or cancel a cohort",
                call(co.set_cohort_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "issue-add": (
                "issue garments to an active cohort, inside its allowance",
                call(
                    agri_issues.add_issue,
                    "code",
                    "cohort",
                    "garment",
                    "quantity",
                    "unit_price_cents",
                    "issued_on",
                    actor=True,
                    kw={"replacement_bps": "replacement_bps"},
                ),
                c.spec(
                    "code! cohort! garment! quantity:int! unit-price-cents:int!",
                    "issued-on! replacement-bps:int=10000",
                ),
            ),
            "issue-list": (
                "garment issues by cohort and status",
                call(agri_issues.list_issues, "cohort", "status", "limit"),
                c.spec("cohort status @limit"),
            ),
            "issue-return": (
                "record returned and lost garments, lost charge exact",
                call(
                    agri_issues.record_return,
                    "code",
                    "returned_quantity",
                    "lost_quantity",
                    "on",
                    actor=True,
                ),
                c.spec("=code returned-quantity:int! lost-quantity:int! on!"),
            ),
            "issue-close": (
                "close a settled issue (second person on a lost charge)",
                call(agri_issues.close_issue, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "programme-add": (
                "draft a hygiene garment programme for one zone",
                call(
                    hy.add_programme,
                    "code",
                    "site",
                    "name",
                    "zone",
                    "garment",
                    "wearers",
                    "changes_per_day",
                    "unit_price_cents",
                    "starts_on",
                    "ends_on",
                    actor=True,
                    kw={
                        "operating_days_per_week": "operating_days_per_week",
                        "pass_threshold_bps": "pass_threshold_bps",
                        "audit_interval_days": "audit_interval_days",
                    },
                ),
                c.spec(
                    "code! site! name! zone! garment! wearers:int!",
                    "changes-per-day:int! unit-price-cents:int! starts-on! ends-on!",
                    "operating-days-per-week:int=5 pass-threshold-bps:int=9000",
                    "audit-interval-days:int=30",
                ),
            ),
            "programme-list": (
                "hygiene programmes by site and status",
                call(hy.list_programmes, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "programme-status": (
                "activate, suspend, end or cancel a programme",
                call(hy.set_programme_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "demand-check": (
                "pieces and cost for a span (exit 1 when not compliant)",
                call(
                    hy.demand_check,
                    "code",
                    "on",
                    kw={"days": "days"},
                    negative_unless_key="compliant",
                ),
                c.spec("=code on! days:int=1"),
            ),
            "audit-record": (
                "record a hygiene audit (exit 1 on a failed threshold)",
                _audit,
                c.spec(
                    "code! programme! audited-on! checks-total:int!",
                    "checks-passed:int! corrective-due-on",
                ),
            ),
            "audit-list": (
                "hygiene audits by programme and status",
                call(au.list_audits, "programme", "status", "limit"),
                c.spec("programme status @limit"),
            ),
            "audit-close": (
                "close an audit (second person + note after a failure)",
                call(
                    au.close_audit,
                    "code",
                    "on",
                    actor=True,
                    kw={"note": "note"},
                ),
                c.spec("=code on! note:default="),
            ),
        },
    )
    register_ops(group)
