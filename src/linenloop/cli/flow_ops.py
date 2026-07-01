"""Flow operations leaves: bottlenecks, TOC, DBR, throughput, scenarios.

Exit 1 is the negative answer: saturated constraint, red buffer,
unallocated scenario projection, unready overview.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from linenloop import (
    flow_bottlenecks,
    flow_dbr,
    flow_overview,
    flow_plans,
    flow_scenarios,
    flow_throughput,
    flow_toc,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler
bn = flow_bottlenecks
toc = flow_toc
dbr = flow_dbr
tp = flow_throughput
sc = flow_scenarios
ov = flow_overview
pl = flow_plans


def _analyse(db: Database, a: Args) -> Result:
    result = bn.analyse_bottleneck(
        db, c.actor_from(a), a.code, a.network, a.profile, a.on, plan=a.plan or ""
    )
    return result, 1 if int(result["constraint_utilisation_bps"]) >= 10000 else 0


def _buffer_check(db: Database, a: Args) -> Result:
    result = dbr.check_buffer(db, a.code, a.queue_grams)
    return result, 1 if result["zone"] == "red" else 0


def _evaluate(db: Database, a: Args) -> Result:
    result = sc.evaluate_scenario(db, c.actor_from(a), a.code, a.on, strategy=a.strategy)
    return result, 1 if int(result["projected_unallocated_grams"]) > 0 else 0


def register_ops(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "plan-move": (
                "reject a plan, or supersede an adopted one by its replacement",
                call(
                    pl.move_plan,
                    "code",
                    "status",
                    actor=True,
                    kw={"replacement": "replacement"},
                ),
                c.spec("=code status! replacement:default="),
            ),
            "bottleneck-analyse": (
                "rank nodes by utilisation (exit 1 at/above saturation)",
                _analyse,
                c.spec("code! network! profile! on! plan:default="),
            ),
            "bottleneck-list": (
                "bottleneck runs by network, newest first",
                call(bn.list_runs, "network", "limit"),
                c.spec("network @limit"),
            ),
            "bottleneck-show": (
                "one bottleneck run with its ranked lines",
                call(bn.run_detail, "code"),
                c.spec("=code"),
            ),
            "toc-add": (
                "open a five-focusing-steps cycle on a constraint node",
                call(
                    toc.add_cycle,
                    "code",
                    "network",
                    "name",
                    "constraint",
                    "owner",
                    "started_on",
                    actor=True,
                    kw={"step_days": "step_days"},
                ),
                c.spec(
                    "code! network! name! constraint! owner! started-on!",
                    "step-days:int=14",
                ),
            ),
            "toc-list": (
                "TOC cycles by network and status",
                call(toc.list_cycles, "network", "status", "limit"),
                c.spec("network status @limit"),
            ),
            "toc-show": (
                "one TOC cycle with steps and constraint history",
                call(toc.cycle_detail, "code"),
                c.spec("=code"),
            ),
            "toc-step": (
                "complete the current focusing step with an outcome",
                call(
                    toc.complete_step,
                    "code",
                    "step",
                    "on",
                    "outcome",
                    actor=True,
                ),
                c.spec("=code step! on! outcome!"),
            ),
            "constraint-record": (
                "record a constraint in the network history",
                call(
                    toc.record_constraint,
                    "network",
                    "node",
                    "identified_on",
                    "utilisation_bps",
                    actor=True,
                    kw={"note": "note", "relieved_on": "relieved_on"},
                ),
                c.spec(
                    "network! node! identified-on! utilisation-bps:int!",
                    "note:default= relieved-on:default=",
                ),
            ),
            "dbr-add": (
                "drum-buffer-rope policy sized from the drum rate",
                call(
                    dbr.add_policy,
                    "code",
                    "network",
                    "drum",
                    "buffer_minutes",
                    "rope_minutes",
                    "release_interval_minutes",
                    actor=True,
                ),
                c.spec(
                    "code! network! drum! buffer-minutes:int!",
                    "rope-minutes:int! release-interval-minutes:int!",
                ),
            ),
            "dbr-status": (
                "retire a drum-buffer-rope policy",
                call(dbr.set_policy_status, "code", "status", actor=True),
                c.spec("=code status!"),
            ),
            "dbr-check": (
                "buffer penetration and zone for a drum queue (exit 1 red)",
                _buffer_check,
                c.spec("=code queue-grams:int!"),
            ),
            "throughput-add": (
                "ledger a T/I/OE period in integer cents",
                call(
                    tp.add_period,
                    "code",
                    "network",
                    "period_start",
                    "period_end",
                    "revenue_cents",
                    "truly_variable_cents",
                    "inventory_cents",
                    "operating_expense_cents",
                    "investment_cents",
                    actor=True,
                    kw={"constraint_node": "constraint"},
                ),
                c.spec(
                    "code! network! @period revenue-cents:int!",
                    "truly-variable-cents:int! inventory-cents:int!",
                    "operating-expense-cents:int! investment-cents:int!",
                    "constraint:default=",
                ),
            ),
            "throughput-list": (
                "throughput periods by network and status",
                call(tp.list_periods, "network", "status", "limit"),
                c.spec("network status @limit"),
            ),
            "throughput-finalise": (
                "finalise a throughput period (second person, dated)",
                call(tp.finalise_period, "code", "on", actor=True),
                c.spec("=code on!"),
            ),
            "scenario-add": (
                "define a what-if scenario over an active profile",
                call(
                    sc.add_scenario,
                    "code",
                    "network",
                    "profile",
                    "name",
                    "kind",
                    actor=True,
                    kw={"delta_bps": "delta_bps", "target_node": "target"},
                ),
                c.spec(
                    "code! network! profile! name! kind!",
                    "delta-bps:int=0 target:default=",
                ),
            ),
            "scenario-evaluate": (
                "project a scenario (exit 1 when demand is left unallocated)",
                _evaluate,
                c.spec("=code on! strategy:default=balanced"),
            ),
            "scenario-decide": (
                "adopt an evaluated scenario as a plan, or reject it",
                call(
                    sc.decide_scenario,
                    "code",
                    "decision",
                    "on",
                    actor=True,
                    kw={"plan_code": "plan_code", "strategy": "strategy"},
                ),
                c.spec(
                    "=code decision! on! plan-code:default=",
                    "strategy:default=balanced",
                ),
            ),
            "overview": (
                "flow readiness digest (exit 1 when not ready)",
                call(ov.flow_overview, "as_of", negative_unless_key="ready"),
                c.spec("as-of!"),
            ),
        },
    )
