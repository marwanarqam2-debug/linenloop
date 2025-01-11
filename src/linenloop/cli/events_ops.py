"""Events operations leaves: deposits, windows, counts, towels, settlement.

Shares the ``events`` group registered in
:mod:`linenloop.cli.events`. Exit 1 is the negative answer: a
deposit statement that does not reconcile, a window board with
missed or late windows, a count variance carrying harm, a towel
depth shortfall, an unreconciled settlement, an overview with
issues. Count lines arrive as ``ITEM=counted:minor:major`` so one
leaf records the whole on-site count, graded.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    events_counts,
    events_deposits,
    events_planning,
    events_reports,
    events_settlement,
    events_towels,
    events_windows,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result, call_handler
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.events_counts import CountSpec

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg = c.required, c.integer
dp, wn, ct = events_deposits, events_windows, events_counts
tw, st, rp, pl = events_towels, events_settlement, events_reports, events_planning


def parse_count_spec(text: str) -> CountSpec:
    """Parse ``ITEM=counted:minor:major,...``; duplicates refuse."""
    spec: CountSpec = {}
    for part in text.split(","):
        code, sep, rest = part.partition("=")
        code = code.strip()
        if not sep or not code:
            raise ValidationError(f"count lines look like ITEM=counted:minor:major: {part!r}")
        if code in spec:
            raise ValidationError(f"count names item {code} twice")
        fields = rest.strip().split(":")
        if len(fields) != 3:
            raise ValidationError(f"count lines look like ITEM=counted:minor:major: {part!r}")
        try:
            counted, minor, major = (int(field) for field in fields)
        except ValueError:
            raise ValidationError(f"count quantities are whole numbers: {part!r}") from None
        spec[code] = (counted, minor, major)
    if not spec:
        raise ValidationError("a count must name at least one item")
    return spec


def _count_record(db: Database, a: Args) -> Result:
    result = ct.record_count(
        db,
        c.actor_from(a),
        a.code,
        a.booking,
        a.phase,
        a.counted_at,
        parse_count_spec(a.lines),
        a.notes or "",
    )
    return result, 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "deposit-hold": (
                "hold damage-deposit money against a booking",
                call_handler(
                    dp.hold_deposit,
                    "code",
                    "amount",
                    "on",
                    "reference",
                    actor=True,
                    money=(("amount", "deposit amount"),),
                ),
                c.spec("=code amount! on! reference!"),
            ),
            "deposit-release": (
                "release deposit money not needed for graded charges",
                call_handler(
                    dp.release_deposit,
                    "code",
                    "amount",
                    "on",
                    "reference",
                    actor=True,
                    money=(("amount", "deposit amount"),),
                ),
                c.spec("=code amount! on! reference!"),
            ),
            "deposit-forfeit": (
                "forfeit held deposit against graded charges, with a reason",
                call_handler(
                    dp.forfeit_deposit,
                    "code",
                    "amount",
                    "on",
                    "reference",
                    "reason",
                    actor=True,
                    money=(("amount", "deposit amount"),),
                ),
                c.spec("=code amount! on! reference! reason!"),
            ),
            "deposit-statement": (
                "deposit ledger and reconciliation (exit 1 if unreconciled)",
                call_handler(
                    dp.deposit_statement,
                    "code",
                    negative_unless_key="reconciled",
                ),
                c.spec("=code"),
            ),
            "window-plan": (
                "plan a delivery or collection window around the event",
                call_handler(
                    wn.plan_window,
                    "code",
                    "booking",
                    "kind",
                    "window_start",
                    "window_end",
                    "crew",
                    actor=True,
                ),
                c.spec("code! booking! kind! window-start! window-end! crew:default="),
            ),
            "window-status": (
                "confirm, complete, miss or cancel a window",
                call_handler(wn.set_window_status, "code", "status", "actual_at", actor=True),
                c.spec("=code status! actual-at:default="),
            ),
            "window-board": (
                "one venue-day of windows (exit 1 on missed or late)",
                call_handler(wn.window_board, "venue", "on", negative_key="has_problems"),
                c.spec("venue! on!"),
            ),
            "count-record": (
                "record a delivery/mid-event/collection count, graded",
                _count_record,
                c.spec("code! booking! phase! counted-at! lines! notes:default="),
            ),
            "count-variance": (
                "planned vs delivered vs returned per line (exit 1 on harm)",
                call_handler(ct.count_variance, "code", negative_key="has_harm"),
                c.spec("=code"),
            ),
            "towel-profile-add": (
                "state gym/spa towel demand (members, rates, peak profile)",
                call_handler(
                    tw.add_towel_profile,
                    "code",
                    "venue",
                    "item",
                    "members",
                    "visits_milli",
                    "towels_milli",
                    "peak_bps",
                    "peak_days",
                    "turnaround_days",
                    "safety_bps",
                    "par_stock",
                    actor=True,
                ),
                c.spec(
                    "code! venue! item! members:int! visits-milli:int!",
                    "towels-milli:int! peak-bps:int! peak-days! turnaround-days:int!",
                    "safety-bps:int=0 par-stock:int=0",
                ),
            ),
            "towel-snapshot": (
                "record a day's members, visits and towels used",
                call_handler(
                    tw.record_membership_snapshot,
                    "code",
                    "on",
                    "members",
                    "visits",
                    "towels_used",
                    actor=True,
                ),
                c.spec("=code on! members:int! visits:int! towels-used:int!"),
            ),
            "towel-depth": (
                "required towel depth for a date (exit 1 on shortfall)",
                call_handler(tw.towel_depth, "code", "on", negative_key="has_shortfall"),
                c.spec("=code on!"),
            ),
            "settlement-generate": (
                "generate the post-event settlement account",
                call_handler(st.generate_settlement, "code", "booking", "on", actor=True),
                c.spec("code! booking! on!"),
            ),
            "settlement-show": (
                "one settlement with lines (exit 1 if unreconciled)",
                call_handler(st.get_settlement, "code", negative_unless_key="reconciled"),
                c.spec("=code"),
            ),
            "settlement-finalise": (
                "finalise a settlement (not its generator) and settle",
                call_handler(st.finalise_settlement, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "deposit-exposure": (
                "held deposits aged, overdue releases named (exit 1 if any)",
                call_handler(pl.deposit_exposure, "as_of", negative_key="has_overdue"),
                c.spec("as-of!"),
            ),
            "window-conflicts": (
                "promised windows vs bays/live events (exit 1 on collisions)",
                call_handler(
                    pl.window_conflicts,
                    "venue",
                    "period_start",
                    "period_end",
                    negative_key="has_conflicts",
                ),
                c.spec("venue! period-start! period-end!"),
            ),
            "towel-forecast": (
                "required towel depth across a horizon (exit 1 on shortfall days)",
                call_handler(
                    pl.towel_forecast,
                    "code",
                    "from",
                    "days",
                    negative_key="has_shortfall",
                ),
                c.spec("=code from! days:int!"),
            ),
            "overview": (
                "period overview: bookings, money, harm, deposits (exit 1 on issues)",
                call_handler(
                    rp.events_overview,
                    "period_start",
                    "period_end",
                    negative_key="has_issues",
                ),
                c.spec("period-start! period-end!"),
            ),
            "harm-report": (
                "loss and damage by item for a period (exit 1 on harm)",
                call_handler(
                    rp.harm_by_item,
                    "period_start",
                    "period_end",
                    negative_key="has_harm",
                ),
                c.spec("period-start! period-end!"),
            ),
            "venue-utilisation": (
                "booked minutes vs period minutes for one venue",
                call_handler(rp.venue_utilisation, "venue", "period_start", "period_end"),
                c.spec("venue! period-start! period-end!"),
            ),
        },
    )
