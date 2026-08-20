"""Campus operations leaves: kit in play to readiness.

Shares the ``campus`` group registered in
:mod:`linenloop.cli.campus`. Exit 1 is the negative answer: a
fixture return that raises a kit charge, a peak plan whose crew
or fitting seats fall short, an overview that is not ready.
Charge approval, charge waivers and lost-property disposal are
second-person acts, so the actor flag matters on those leaves.
Money flags are decimal amounts parsed exactly to integer cents.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    campus_charges,
    campus_credits,
    campus_fittings,
    campus_fixtures,
    campus_lost,
    campus_overview,
    campus_peak,
    campus_reports,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
fx, ft, cr = campus_fixtures, campus_fittings, campus_credits
lp, ch, pk = campus_lost, campus_charges, campus_peak
rp, ov = campus_reports, campus_overview


def _return(db: Database, a: Args) -> Result:
    result = fx.return_fixture(db, c.actor_from(a), a.code, a.returned, a.lost, a.damaged, a.on)
    return result, 1 if int(result["charge_cents"]) > 0 else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "fixture-issue": (
                "issue kit for a fixture from available stock",
                call(fx.issue_fixture, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "fixture-return": (
                "return kit exactly accounted (exit 1 when charged)",
                _return,
                c.spec("=code returned:int! lost:int! damaged:int! on!"),
            ),
            "fixture-settle": (
                "pay or waive a kit charge (waiver is second-person)",
                call(fx.settle_fixture, "code", "outcome", "on", actor=True),
                c.spec("=code outcome! on!"),
            ),
            "fitting-add": (
                "schedule a fitting session for an intake cohort",
                call(
                    ft.add_fitting,
                    "code",
                    "institution",
                    "cohort",
                    "session_on",
                    "capacity",
                    actor=True,
                ),
                c.spec("code! institution! cohort! session-on! capacity:int!"),
            ),
            "fitting-book": (
                "book seats into a fitting session within capacity",
                call(ft.book_fitting, "code", "seats", "on", actor=True),
                c.spec("=code seats:int! on!"),
            ),
            "fitting-move": (
                "complete a fitting with attendance, or cancel it",
                call(
                    ft.move_fitting,
                    "code",
                    "status",
                    actor=True,
                    kw={"on": "on", "attended": "attended"},
                ),
                c.spec("=code status! on:default= attended:int"),
            ),
            "credit-open": (
                "open a student laundry credit account",
                call(
                    cr.open_account,
                    "code",
                    "institution",
                    "student",
                    "opened_on",
                    actor=True,
                ),
                c.spec("code! institution! student! opened-on!"),
            ),
            "credit-topup": (
                "add prepaid credit to a student account",
                call(
                    cr.top_up,
                    "code",
                    "amount",
                    "on",
                    actor=True,
                    money=("amount",),
                    kw={"reference": "reference"},
                ),
                c.spec("=code amount! on! reference:default="),
            ),
            "credit-spend": (
                "spend credit on laundry, never beyond the balance",
                call(
                    cr.spend,
                    "code",
                    "amount",
                    "on",
                    actor=True,
                    money=("amount",),
                    kw={"reference": "reference"},
                ),
                c.spec("=code amount! on! reference:default="),
            ),
            "credit-waive": (
                "waive past spending (second person, reasoned, capped)",
                call(
                    cr.waive,
                    "code",
                    "amount",
                    "on",
                    "reason",
                    actor=True,
                    money=("amount",),
                ),
                c.spec("=code amount! on! reason!"),
            ),
            "credit-show": (
                "one account with entries and movement totals",
                call(cr.account_detail, "code"),
                c.spec("=code"),
            ),
            "credit-status": (
                "freeze, reactivate or close an account (zero to close)",
                call(cr.set_account_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "lost-add": (
                "log found property with its claim window",
                call(
                    lp.add_lost,
                    "code",
                    "institution",
                    "kind",
                    "description",
                    "found_on",
                    "window_days",
                    actor=True,
                    kw={"hall_code": "hall"},
                ),
                c.spec(
                    "code! institution! kind! description! found-on!",
                    "window-days:int=30 hall:default=",
                ),
            ),
            "lost-claim": (
                "hand held property to its claimant within the window",
                call(lp.claim_lost, "code", "claimant", "on", actor=True),
                c.spec("=code claimant! on!"),
            ),
            "lost-dispose": (
                "dispose of or donate unclaimed property (second person)",
                call(lp.dispose_lost, "code", "outcome", "on", actor=True),
                c.spec("=code outcome! on!"),
            ),
            "lost-list": (
                "lost property by institution and status",
                call(lp.list_lost, "institution", "status", "limit"),
                c.spec("institution status @limit"),
            ),
            "charge-add": (
                "draft a charge run apportioned exactly by basis",
                call(
                    ch.add_charge_run,
                    "code",
                    "institution",
                    "label",
                    "basis",
                    "period_start",
                    "period_end",
                    "total",
                    actor=True,
                    money=("total",),
                    kw={"term_code": "term"},
                ),
                c.spec(
                    "code! institution! label! basis! period-start!",
                    "period-end! total! term:default=",
                ),
            ),
            "charge-approve": (
                "approve a charge run (second person)",
                call(ch.approve_charge_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-post": (
                "post an approved charge run",
                call(ch.post_charge_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-show": (
                "one charge run with lines and reconciliation",
                call(ch.get_charge_run, "code"),
                c.spec("=code"),
            ),
            "peak-plan": (
                "peak window demand and readiness (exit 1 when not ready)",
                call(
                    pk.peak_plan,
                    "institution",
                    "starts_on",
                    "ends_on",
                    negative_unless_key="ready",
                ),
                c.spec("institution! starts-on! ends-on!"),
            ),
            "report-occupancy": (
                "hall occupancy, par and weekly washes",
                call(rp.occupancy_report, "institution"),
                c.spec("institution"),
            ),
            "overview": (
                "campus readiness digest (exit 1 when not ready)",
                call(
                    ov.campus_overview,
                    "as_of",
                    "window_days",
                    negative_unless_key="ready",
                ),
                c.spec("as-of! window-days:int=30"),
            ),
        },
    )
