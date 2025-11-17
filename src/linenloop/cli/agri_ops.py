"""Agri operations leaves: peak plans, soil charges, accommodation.

Shares the ``agri`` group registered in :mod:`linenloop.cli.agri`.
Exit 1 is the negative answer: a peak plan approved with an
uncovered shortfall, an overview with a corrective audit or a
draft plan still outstanding.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import agri_accommodation, agri_overview, agri_peak, agri_soil
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pk, so, ac, ov = agri_peak, agri_soil, agri_accommodation, agri_overview


def _approve(db: Database, a: Args) -> Result:
    result = pk.approve_plan(db, c.actor_from(a), a.code, a.on)
    return result, 1 if int(result["shortfall_pieces"]) > 0 else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "plan-add": (
                "draft a harvest peak demand plan for a holding",
                call(
                    pk.add_plan,
                    "code",
                    "holding",
                    "name",
                    "season",
                    "period_start",
                    "period_end",
                    "base_daily_pieces",
                    "peak_daily_pieces",
                    "capacity_pieces",
                    actor=True,
                ),
                c.spec(
                    "code! holding! name! season! @period",
                    "base-daily-pieces:int! peak-daily-pieces:int!",
                    "capacity-pieces:int!",
                ),
            ),
            "plan-line-add": (
                "add one forecast week to a draft peak plan",
                call(pk.add_line, "plan", "week_start", "forecast_pieces", actor=True),
                c.spec("plan! week-start! forecast-pieces:int!"),
            ),
            "plan-show": (
                "one peak plan with its week allocations",
                call(pk.get_plan, "code"),
                c.spec("=code"),
            ),
            "plan-approve": (
                "approve a plan: capacity apportioned exactly (exit 1 on shortfall)",
                _approve,
                c.spec("=code on!"),
            ),
            "plan-status": (
                "activate, complete or cancel a peak plan",
                call(pk.set_plan_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "charge-add": (
                "draft a soil/contamination grading charge for a site",
                call(
                    so.add_charge,
                    "code",
                    "site",
                    "name",
                    actor=True,
                    kw={"surcharge_bps": "surcharge_bps"},
                ),
                c.spec("code! site! name! surcharge-bps:int=0"),
            ),
            "charge-line-add": (
                "add one soil grade line to a draft charge",
                call(so.add_line, "charge", "grade", "pieces", "rate_cents", actor=True),
                c.spec("charge! grade! pieces:int! rate-cents:int!"),
            ),
            "charge-show": (
                "one soil charge with its grade lines",
                call(so.get_charge, "code"),
                c.spec("=code"),
            ),
            "charge-assess": (
                "assess a charge: surcharge split across grades exactly",
                call(so.assess_charge, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "charge-decide": (
                "approve or waive an assessed charge (second person)",
                call(so.decide_charge, "code", "decision", "on", actor=True),
                c.spec("=code decision! on!"),
            ),
            "block-add": (
                "draft a seasonal accommodation linen block",
                call(
                    ac.add_block,
                    "code",
                    "site",
                    "name",
                    "beds",
                    "unit_price_cents",
                    "starts_on",
                    "ends_on",
                    actor=True,
                    kw={
                        "sets_per_bed": "sets_per_bed",
                        "changes_per_week": "changes_per_week",
                    },
                ),
                c.spec(
                    "code! site! name! beds:int! unit-price-cents:int!",
                    "starts-on! ends-on! sets-per-bed:int=1 changes-per-week:int=1",
                ),
            ),
            "block-list": (
                "accommodation blocks by site and status",
                call(ac.list_blocks, "site", "status", "limit"),
                c.spec("site status @limit"),
            ),
            "block-status": (
                "activate, close or cancel an accommodation block",
                call(ac.set_block_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "block-week-add": (
                "record one occupied week, pieces and charge derived",
                call(ac.record_week, "block", "week_start", "occupied_beds", actor=True),
                c.spec("block! week-start! occupied-beds:int!"),
            ),
            "block-show": (
                "one accommodation block with its occupied weeks",
                call(ac.get_block, "code"),
                c.spec("=code"),
            ),
            "overview": (
                "agri readiness digest (exit 1 on corrective audit/draft plan)",
                call(ov.agri_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
