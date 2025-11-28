"""Depot operations leaves: agency kits, welfare, peak, charges.

Shares the ``depot`` group registered in
:mod:`linenloop.cli.depot`. Exit 1 is the negative answer: a
towel count short of stock, a peak plan short of kits, an
overview with an overdue inspection, a balance owing, a towel
shortage, a peak shortfall or a draft charge run.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import depot_agency, depot_demand, depot_overview, depot_welfare
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
ag, we, de, ov = depot_agency, depot_welfare, depot_demand, depot_overview


def _towel_count(db: Database, a: Args) -> Result:
    result = we.record_count(
        db,
        c.actor_from(a),
        a.code,
        a.service,
        a.counted_on,
        a.clean_count,
        soiled_count=a.soiled_count,
        in_use_count=a.in_use_count,
    )
    return result, 1 if result["result"] == "shortage" else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "kit-add": (
                "draft an agency onboarding garment kit",
                call(
                    ag.add_kit,
                    "code",
                    "depot",
                    "agency",
                    "role",
                    "name",
                    actor=True,
                    kw={"stock_count": "stock_count", "deposit_cents": "deposit_cents"},
                ),
                c.spec(
                    "code! depot! agency! role! name! stock-count:int=0",
                    "deposit-cents:int=0",
                ),
            ),
            "kit-line-add": (
                "add a garment line to a draft agency kit",
                call(
                    ag.add_kit_line,
                    "kit",
                    "garment",
                    "garment_name",
                    "qty",
                    actor=True,
                    kw={
                        "unit_charge_cents": "unit_charge_cents",
                        "replacement_unit_cents": "replacement_unit_cents",
                    },
                ),
                c.spec(
                    "kit! garment! garment-name! qty:int!",
                    "unit-charge-cents:int=0 replacement-unit-cents:int=0",
                ),
            ),
            "kit-show": (
                "one agency kit with lines, stock out and available",
                call(ag.get_kit, "code"),
                c.spec("=code"),
            ),
            "agency-issue": (
                "issue a kit to an agency worker for an assignment",
                call(
                    ag.issue_kit,
                    "code",
                    "kit",
                    "worker",
                    "worker_name",
                    "starts_on",
                    "ends_on",
                    actor=True,
                ),
                c.spec("code! kit! worker! worker-name! starts-on! ends-on!"),
            ),
            "agency-list": (
                "agency issues by kit, agency and status",
                call(ag.list_issues, "kit", "agency", "status", "limit"),
                c.spec("kit agency status @limit"),
            ),
            "agency-return": (
                "return a kit: missing garments, deposit applied, balance",
                call(ag.return_kit, "code", "returned_garments", "on", actor=True),
                c.spec("=code returned-garments:int! on!"),
            ),
            "agency-close": (
                "close a returned agency issue (second person)",
                call(ag.close_issue, "code", "on", actor=True, kw={"waive_cents": "waive_cents"}),
                c.spec("=code on! waive-cents:int=0"),
            ),
            "welfare-add": (
                "draft a locker/shower towel service",
                call(
                    we.add_service,
                    "code",
                    "depot",
                    "kind",
                    "name",
                    "towel_stock",
                    "towel_par",
                    "wash_cycle_days",
                    actor=True,
                    kw={
                        "weekly_charge_cents": "weekly_charge_cents",
                        "replacement_cents": "replacement_cents",
                    },
                ),
                c.spec(
                    "code! depot! kind! name! towel-stock:int! towel-par:int!",
                    "wash-cycle-days:int! weekly-charge-cents:int=0",
                    "replacement-cents:int=0",
                ),
            ),
            "welfare-list": (
                "welfare towel services by depot and status",
                call(we.list_services, "depot", "status", "limit"),
                c.spec("depot status @limit"),
            ),
            "towel-count": (
                "count clean/soiled/in-use towels (exit 1 on shortage)",
                _towel_count,
                c.spec(
                    "code! service! counted-on! clean-count:int!",
                    "soiled-count:int=0 in-use-count:int=0",
                ),
            ),
            "peak-add": (
                "draft a peak agency demand plan priced from a kit",
                call(
                    de.add_plan,
                    "code",
                    "depot",
                    "kit",
                    "name",
                    "period_start",
                    "period_end",
                    "base_headcount",
                    "peak_headcount",
                    actor=True,
                    kw={"sets_per_person": "sets_per_person"},
                ),
                c.spec(
                    "code! depot! kit! name! @period base-headcount:int!",
                    "peak-headcount:int! sets-per-person:int=1",
                ),
            ),
            "peak-line-add": (
                "add one peak week of agency workers to a draft plan",
                call(de.add_plan_line, "plan", "week_start", "agency_workers", actor=True),
                c.spec("plan! week-start! agency-workers:int!"),
            ),
            "peak-show": (
                "one peak plan with weekly lines and totals",
                call(de.get_plan, "code"),
                c.spec("=code"),
            ),
            "peak-confirm": (
                "confirm a peak plan (second person)",
                call(de.confirm_plan, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "peak-check": (
                "peak-week demand against kit stock (exit 1 when short)",
                call(de.peak_check, "code", negative_unless_key="ready"),
                c.spec("=code"),
            ),
            "charge-add": (
                "draft a period charge run to split across depots",
                call(
                    de.add_charge_run,
                    "code",
                    "name",
                    "period_start",
                    "period_end",
                    "total_cents",
                    actor=True,
                ),
                c.spec("code! name! @period total-cents:int!"),
            ),
            "charge-line-add": (
                "add a depot weight (worker-weeks) to a draft charge run",
                call(de.add_charge_line, "run", "depot", "weight", actor=True),
                c.spec("run! depot! weight:int!"),
            ),
            "charge-finalise": (
                "apportion a charge run exactly (second person)",
                call(de.finalise_charge_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "overview": (
                "depot readiness digest (exit 1 when not ready)",
                call(ov.depot_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
