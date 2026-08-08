"""Energy leaves for water reuse, demand response and abatement.

Split from :mod:`linenloop.cli.energy` for module size; registers
into the same ``energy`` group. Negative answers exit 1: a water
simulation that overflows or blowdowns, a settlement that falls
short of commitment, a curve that misses its target.
"""

from __future__ import annotations

from argparse import Namespace
from typing import TYPE_CHECKING, Any

from linenloop import (
    abatement,
    demand_response,
    energy_audit,
    energy_reports,
    energy_scenarios,
    load_profile,
    water_reuse,
)
from linenloop.cli import common as c
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

call = c.call_handler


def _simulate(db: Database, a: Namespace) -> tuple[Any, int]:
    run = water_reuse.run_reuse_simulation(
        db,
        c.actor_from(a),
        a.code,
        a.tank,
        a.days,
        a.rinse_litres,
        a.demand_litres,
        a.inflow_conc,
        a.initial_level,
    )
    dirty = int(run["overflow_litres"]) > 0 or int(run["blowdown_litres"]) > 0
    return run, 1 if dirty else 0


def _settle(db: Database, a: Namespace) -> tuple[Any, int]:
    event = demand_response.settle_event(
        db, c.actor_from(a), a.code, a.baseline_milli_kwh, a.actual_milli_kwh, a.baseline_days
    )
    return event, 0 if int(event["performance_bps"]) >= 10000 else 1


def _audit(db: Database, a: Namespace) -> tuple[Any, int]:
    result = energy_audit.audit(db)
    bad = result["counts"]["fail"] + result["counts"]["warn"]
    return result, 1 if bad else 0


def _curve(db: Database, a: Namespace) -> tuple[Any, int]:
    run = abatement.run_curve(
        db, c.actor_from(a), a.code, a.discount_bps, a.energy_millicents, a.target_kg
    )
    missed = a.target_kg is not None and not run["target_reached"]
    return run, 1 if missed else 0


def register_into(group: SubParsers) -> None:
    c.register_table(
        group,
        {
            "tank-add": (
                "add a rinse-water reclaim tank",
                call(
                    water_reuse.add_tank,
                    "code",
                    "name",
                    "capacity_litres",
                    "reclaim_bps",
                    "max_conc",
                    "removal_bps",
                    "plant",
                    actor=True,
                ),
                c.spec(
                    "code! name! capacity-litres:int! reclaim-bps:int!",
                    "max-conc:int! removal-bps:int=0 plant",
                ),
            ),
            "tank-show": (
                "show one reclaim tank",
                call(water_reuse.get_tank, "code"),
                c.spec("=code"),
            ),
            "tank-list": (
                "list reclaim tanks",
                call(water_reuse.list_tanks, "status", "limit"),
                c.spec("status @limit"),
            ),
            "water-simulate": (
                "simulate a reclaim loop (exit 1 on overflow/blowdown)",
                _simulate,
                c.spec(
                    "code! tank! days:int! rinse-litres:int!",
                    "demand-litres:int! inflow-conc:int=0 initial-level:int=0",
                ),
            ),
            "water-show": (
                "show one water reuse run with its days",
                call(water_reuse.get_reuse_run, "code"),
                c.spec("=code"),
            ),
            "water-list": (
                "list water reuse runs",
                call(water_reuse.list_reuse_runs, "limit"),
                c.spec("@limit"),
            ),
            "dr-create": (
                "create a demand-response event",
                call(
                    demand_response.create_event,
                    "code",
                    "window_start",
                    "window_end",
                    "committed_milli_kw",
                    "incentive_millicents",
                    "penalty_millicents",
                    "plant",
                    "meter",
                    actor=True,
                ),
                c.spec(
                    "code! window-start! window-end! committed-milli-kw:int!",
                    "incentive-millicents:int! penalty-millicents:int! plant meter",
                ),
            ),
            "dr-show": (
                "show one demand-response event",
                call(demand_response.get_event, "code"),
                c.spec("=code"),
            ),
            "dr-list": (
                "list demand-response events",
                call(demand_response.list_events, "status", "limit"),
                c.spec("status @limit"),
            ),
            "dr-settle": (
                "settle an active event (exit 1 if short of commitment)",
                _settle,
                c.spec(
                    "=code baseline-milli-kwh:int actual-milli-kwh:int",
                    "baseline-days:int=7",
                ),
            ),
            "dr-report": (
                "settled demand-response totals for a period",
                call(demand_response.event_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "dr-capacity": (
                "committed demand-response capacity",
                call(demand_response.committed_capacity, "plant"),
                c.spec("plant"),
            ),
            "measure-add": (
                "add a carbon abatement measure",
                call(
                    abatement.add_measure,
                    "code",
                    "name",
                    "category",
                    "capex_cents",
                    "lifetime_years",
                    "abatement_kg",
                    "annual_opex_cents",
                    "energy_saved_milli_kwh",
                    "plant",
                    actor=True,
                ),
                c.spec(
                    "code! name! category! capex-cents:int! lifetime-years:int!",
                    "abatement-kg:int! annual-opex-cents:int=0",
                    "energy-saved-milli-kwh:int=0 plant",
                ),
            ),
            "measure-show": (
                "show one abatement measure",
                call(abatement.get_measure, "code"),
                c.spec("=code"),
            ),
            "measure-list": (
                "list abatement measures",
                call(abatement.list_measures, "status", "limit"),
                c.spec("status @limit"),
            ),
            "measure-categories": (
                "abatement measures by category",
                call(abatement.category_summary),
                c.spec(),
            ),
            "curve": (
                "build an abatement cost curve (exit 1 if target missed)",
                _curve,
                c.spec(
                    "code! discount-bps:int=800 energy-millicents:int=15000",
                    "target-kg:int",
                ),
            ),
            "curve-show": (
                "show one abatement curve run with its lines",
                call(abatement.get_curve_run, "code"),
                c.spec("=code"),
            ),
            "curve-list": (
                "list abatement curve runs",
                call(abatement.list_curve_runs, "limit"),
                c.spec("@limit"),
            ),
            "plant-report": (
                "energy record for one plant",
                call(energy_reports.plant_energy_report, "plant"),
                c.spec("plant!"),
            ),
            "profile": (
                "hour-of-week load profile for a meter",
                call(load_profile.profile_report, "meter", "start", "end"),
                c.spec("meter! start! end!"),
            ),
            "forecast": (
                "replay historical load shape as a forecast",
                call(load_profile.forecast_week, "meter", "start", "end", "weeks"),
                c.spec("meter! start! end! weeks:int=1"),
            ),
            "audit": (
                "energy findings from recorded data (exit 1 on warn/fail)",
                _audit,
                c.spec(),
            ),
            "batch-costs": (
                "metered utility cost by wash programme",
                call(energy_audit.batch_energy_costs, "period_start", "period_end"),
                c.spec("@period"),
            ),
            "scenario": (
                "annualised rollup of named runs",
                call(
                    energy_scenarios.scenario,
                    "shift_plans",
                    "heat_runs",
                    "water_runs",
                    "dr_events",
                    "operating_days",
                ),
                c.spec(
                    "shift-plans:default= heat-runs:default= water-runs:default=",
                    "dr-events:default= operating-days:int=300",
                ),
            ),
            "summary": (
                "energy headline counts and recorded savings",
                call(energy_reports.energy_summary),
                c.spec(),
            ),
            "savings": (
                "recorded savings created in a period",
                call(energy_reports.savings_report, "period_start", "period_end"),
                c.spec("@period"),
            ),
        },
    )
    c.register_status_verbs(
        group,
        "reclaim tank",
        (("tank-approve", "approved"), ("tank-install", "installed"), ("tank-retire", "retired")),
        water_reuse.set_tank_status,
    )
    c.register_status_verbs(
        group,
        "demand-response event",
        (("dr-notify", "notified"), ("dr-activate", "active"), ("dr-cancel", "cancelled")),
        demand_response.set_event_status,
    )
    c.register_status_verbs(
        group,
        "abatement measure",
        (
            ("measure-approve", "approved"),
            ("measure-implement", "implemented"),
            ("measure-reject", "rejected"),
        ),
        abatement.set_measure_status,
    )
