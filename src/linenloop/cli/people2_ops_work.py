"""People II work leaves: patterns, optimisation, overtime, overview.

Shares the ``people2`` group registered in
:mod:`linenloop.cli.people2`; registered from
:mod:`linenloop.cli.people2_ops` after the wellbeing leaves so
leaf order is unchanged. Exit 1 is the negative answer: a pattern
breaking its rules, an optimisation run with no feasible pattern,
an overview that is not ready.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    people2_optimisation,
    people2_overtime,
    people2_overview,
    people2_patterns,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
pt, op, ot, ov = (
    people2_patterns,
    people2_optimisation,
    people2_overtime,
    people2_overview,
)


def _pattern_add(db: Database, a: Args) -> Result:
    result = pt.add_pattern(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        pt.parse_slots(a.slots),
        anchor_weekday=a.anchor_weekday,
        max_consecutive_work_limit=a.max_consecutive_work,
        min_rest_limit_minutes=a.min_rest_minutes,
        max_nights_limit=a.max_nights,
        max_weekly_minutes_limit=a.max_weekly_minutes,
    )
    return result, 1 if int(result["violation_count"]) > 0 else 0


def _pattern_evaluate(db: Database, a: Args) -> Result:
    result = pt.evaluate_pattern(db, a.code)
    return result, 0 if result["compliant"] else 1


def _optimisation_run(db: Database, a: Args) -> Result:
    result = op.run_optimisation(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.horizon_days,
        a.team_size,
        demand_early=a.demand_early,
        demand_late=a.demand_late,
        demand_night=a.demand_night,
        max_fatigue_points=a.max_fatigue_points,
        pattern_codes=a.patterns or "",
    )
    return result, 0 if result["feasible"] else 1


def _overtime_add(db: Database, a: Args) -> Result:
    result = ot.add_overtime_round(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.period_start,
        a.period_end,
        a.total_minutes,
        ot.parse_entries(a.entries),
    )
    return result, 0


def register_work(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "pattern-add": (
                "define a shift pattern cycle (exit 1 on rule violations)",
                _pattern_add,
                c.spec(
                    "code! name! slots!",
                    "anchor-weekday:int=0 max-consecutive-work:int=6",
                    "min-rest-minutes:int=660 max-nights:int=4",
                    "max-weekly-minutes:int=2880",
                ),
            ),
            "pattern-list": (
                "shift patterns by status, least fatigue first",
                call(pt.list_patterns, "status", "limit"),
                c.spec("status @limit"),
            ),
            "pattern-evaluate": (
                "fatigue, rest and named rule violations (exit 1 if any)",
                _pattern_evaluate,
                c.spec("=code"),
            ),
            "pattern-status": (
                "activate a compliant pattern or retire it",
                call(pt.set_pattern_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "optimisation-run": (
                "search pattern offsets for coverage and fairness (exit 1 infeasible)",
                _optimisation_run,
                c.spec(
                    "code! name! horizon-days:int! team-size:int!",
                    "demand-early:int=0 demand-late:int=0 demand-night:int=0",
                    "max-fatigue-points:int=100000 patterns",
                ),
            ),
            "optimisation-adopt": (
                "adopt a feasible optimisation result (second person)",
                call(op.adopt_run, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "overtime-add": (
                "open a fair-overtime round; entries WORKER:cap:prior:rate;...",
                _overtime_add,
                c.spec("code! name! @period total-minutes:int! entries!"),
            ),
            "overtime-allocate": (
                "water-fill the pool to equalise worker totals",
                call(ot.allocate_overtime, "code", actor=True),
                c.spec("=code"),
            ),
            "overtime-fairness": (
                "per-worker overtime totals, variance and Gini over a period",
                call(ot.overtime_fairness, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "overview": (
                "people II readiness digest (exit 1 when not ready)",
                call(ov.people2_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
