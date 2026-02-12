"""Leisure operations leaves: towels, spa, turnaround, charges.

Shares the ``leisure`` group registered in
:mod:`linenloop.cli.leisure`. Exit 1 is the negative answer: a
towel count or loss report over its limit, a turnaround job
delivered late or a report with late deliveries, a peak plan
short of stock, an overview that is not ready. Money flags are
integer cents; rates are basis points.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    leisure_charges,
    leisure_overview,
    leisure_passes,
    leisure_peak,
    leisure_spa,
    leisure_towels,
    leisure_turnaround,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
tw, sp, ta = leisure_towels, leisure_spa, leisure_turnaround
ch, ps, pk, ov = leisure_charges, leisure_passes, leisure_peak, leisure_overview


def _count_add(db: Database, a: Args) -> Result:
    result = tw.add_count(
        db,
        c.actor_from(a),
        a.code,
        a.programme,
        a.counted_on,
        a.issued,
        a.returned,
        damaged_count=a.damaged,
    )
    return result, 1 if int(result["exceeds_limit"]) else 0


def _loss_report(db: Database, a: Args) -> Result:
    rows = tw.loss_report(db, a.period_start, a.period_end)
    return rows, 1 if any(row["over_limit"] for row in rows) else 0


def _job_move(db: Database, a: Args) -> Result:
    result = ta.move_job(db, c.actor_from(a), a.code, a.status, returned_at=a.returned_at or "")
    return result, 1 if int(result["late_minutes"]) > 0 else 0


def _turnaround_report(db: Database, a: Args) -> Result:
    rows = ta.turnaround_report(db, a.period_start, a.period_end)
    late = any(int(row["delivered"]) > int(row["on_time"]) for row in rows)
    return rows, 1 if late else 0


def _peak_add(db: Database, a: Args) -> Result:
    result = pk.add_peak_plan(
        db,
        c.actor_from(a),
        a.code,
        a.venue,
        a.name,
        a.period_start,
        a.period_end,
        a.baseline_daily_towels,
        a.planned_stock,
        peak_multiplier_bps=a.peak_multiplier_bps,
        buffer_bps=a.buffer_bps,
    )
    return result, 1 if int(result["shortfall"]) > 0 else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "programme-add": (
                "open a towel programme at a venue or gym site",
                call(
                    tw.add_programme,
                    "code",
                    "name",
                    "par_level",
                    actor=True,
                    kw={
                        "venue_code": "venue",
                        "gym_site_code": "gym_site",
                        "item_kind": "item_kind",
                        "exchange_fee_cents": "exchange_fee_cents",
                        "loss_fee_cents": "loss_fee_cents",
                        "max_loss_bps": "max_loss_bps",
                    },
                ),
                c.spec(
                    "code! name! par-level:int! venue:default= gym-site:default=",
                    "item-kind:default=bath_towel exchange-fee-cents:int=0",
                    "loss-fee-cents:int=0 max-loss-bps:int=500",
                ),
            ),
            "programme-list": (
                "towel programmes by status, with owners",
                call(tw.list_programmes, "status", "limit"),
                c.spec("status @limit"),
            ),
            "point-add": (
                "open an exchange point inside a programme's par",
                call(tw.add_exchange_point, "programme", "name", "par_level", actor=True),
                c.spec("programme! name! par-level:int!"),
            ),
            "count-add": (
                "reconcile a day's towels (exit 1 over the loss limit)",
                _count_add,
                c.spec(
                    "code! programme! counted-on! issued:int! returned:int!",
                    "damaged:int=0",
                ),
            ),
            "loss-report": (
                "programmes ranked by loss rate (exit 1 when over limit)",
                _loss_report,
                c.spec("@period"),
            ),
            "treatment-add": (
                "define a spa treatment and its linen recipe",
                call(
                    sp.add_treatment,
                    "code",
                    "venue",
                    "name",
                    actor=True,
                    kw={
                        "duration_minutes": "duration_minutes",
                        "price_cents": "price_cents",
                        "linen_fee_cents": "linen_fee_cents",
                        "towels_per_session": "towels_per_session",
                        "robes_per_session": "robes_per_session",
                        "sheets_per_session": "sheets_per_session",
                    },
                ),
                c.spec(
                    "code! venue! name! duration-minutes:int=60",
                    "price-cents:int=0 linen-fee-cents:int=0",
                    "towels-per-session:int=0 robes-per-session:int=0",
                    "sheets-per-session:int=0",
                ),
            ),
            "session-add": (
                "record a day's spa sessions against a treatment",
                call(
                    sp.add_sessions,
                    "code",
                    "treatment",
                    "session_on",
                    "session_count",
                    actor=True,
                ),
                c.spec("code! treatment! session-on! session-count:int!"),
            ),
            "spa-report": (
                "spa linen usage and charge per venue and treatment",
                call(sp.spa_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "job-add": (
                "collect matchday kit against a turnaround promise",
                call(
                    ta.add_job,
                    "code",
                    "venue",
                    "collected_at",
                    "due_at",
                    actor=True,
                    kw={
                        "fixture_code": "fixture",
                        "pieces": "pieces",
                        "weight_grams": "weight_grams",
                        "value_cents": "value_cents",
                        "penalty_bps_per_hour": "penalty_bps_per_hour",
                    },
                ),
                c.spec(
                    "code! venue! collected-at! due-at! fixture:default=",
                    "pieces:int=0 weight-grams:int=0 value-cents:int=0",
                    "penalty-bps-per-hour:int=0",
                ),
            ),
            "job-move": (
                "advance a turnaround job (exit 1 when delivered late)",
                _job_move,
                c.spec("=code status! returned-at:default="),
            ),
            "job-list": (
                "turnaround jobs by venue and status",
                call(ta.list_jobs, "venue", "status", "limit"),
                c.spec("venue status @limit"),
            ),
            "turnaround-report": (
                "per-venue service level (exit 1 with late deliveries)",
                _turnaround_report,
                c.spec("@period"),
            ),
            "charge-add": (
                "split a charge pool by driver activity, exact to the cent",
                call(
                    ch.add_charge_run,
                    "code",
                    "period_start",
                    "period_end",
                    "driver",
                    "pool_cents",
                    actor=True,
                ),
                c.spec("@period code! driver! pool-cents:int!"),
            ),
            "charge-show": (
                "one charge run with its split lines",
                call(ch.get_charge_run, "code"),
                c.spec("=code"),
            ),
            "charge-finalise": (
                "finalise a charge run (second person)",
                call(ch.finalise_charge_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "pass-add": (
                "sell a season pass for a venue",
                call(
                    ps.add_pass,
                    "code",
                    "venue",
                    "holder_ref",
                    "season_label",
                    "starts_on",
                    "ends_on",
                    "included_fixtures",
                    actor=True,
                    kw={"price_cents": "price_cents"},
                ),
                c.spec(
                    "code! venue! holder-ref! season-label! starts-on! ends-on!",
                    "included-fixtures:int! price-cents:int=0",
                ),
            ),
            "pass-redeem": (
                "admit a pass holder to one fixture",
                call(ps.redeem_pass, "code", "fixture", "admitted_on", actor=True),
                c.spec("=code fixture! admitted-on!"),
            ),
            "pass-list": (
                "season passes by venue and status, with remaining fixtures",
                call(ps.list_passes, "venue", "status", "limit"),
                c.spec("venue status @limit"),
            ),
            "peak-add": (
                "plan peak stock (exit 1 when planned stock falls short)",
                _peak_add,
                c.spec(
                    "code! venue! name! @period baseline-daily-towels:int!",
                    "planned-stock:int! peak-multiplier-bps:int=10000",
                    "buffer-bps:int=0",
                ),
            ),
            "peak-day-add": (
                "detail one peak day's visitors and towels",
                call(
                    pk.add_peak_day,
                    "plan",
                    "plan_on",
                    "expected_visitors",
                    "towels_per_visitor_bps",
                    actor=True,
                ),
                c.spec(
                    "plan! plan-on! expected-visitors:int!",
                    "towels-per-visitor-bps:int!",
                ),
            ),
            "peak-approve": (
                "approve a covered peak plan (second person)",
                call(pk.approve_peak_plan, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "overview": (
                "leisure readiness digest (exit 1 when not ready)",
                call(ov.leisure_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
