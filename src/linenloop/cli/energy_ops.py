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

req, num = c.required, c.integer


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
    c.leaves(
        group,
        (
            "tank-add",
            "add a rinse-water reclaim tank",
            lambda db, a: (
                water_reuse.add_tank(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.capacity_litres,
                    a.reclaim_bps,
                    a.max_conc,
                    a.removal_bps,
                    a.plant,
                ),
                0,
            ),
            (
                req("--code"),
                req("--name"),
                num("--capacity-litres"),
                num("--reclaim-bps"),
                num("--max-conc"),
                num("--removal-bps", 0),
                "--plant",
            ),
        ),
        (
            "tank-show",
            "show one reclaim tank",
            lambda db, a: (water_reuse.get_tank(db, a.code), 0),
            ("code",),
        ),
        (
            "water-simulate",
            "simulate a reclaim loop (exit 1 on overflow/blowdown)",
            _simulate,
            (
                req("--code"),
                req("--tank"),
                num("--days"),
                num("--rinse-litres"),
                num("--demand-litres"),
                num("--inflow-conc", 0),
                num("--initial-level", 0),
            ),
        ),
        (
            "water-show",
            "show one water reuse run with its days",
            lambda db, a: (water_reuse.get_reuse_run(db, a.code), 0),
            ("code",),
        ),
        (
            "dr-create",
            "create a demand-response event",
            lambda db, a: (
                demand_response.create_event(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.window_start,
                    a.window_end,
                    a.committed_milli_kw,
                    a.incentive_millicents,
                    a.penalty_millicents,
                    a.plant,
                    a.meter,
                ),
                0,
            ),
            (
                req("--code"),
                req("--window-start"),
                req("--window-end"),
                num("--committed-milli-kw"),
                num("--incentive-millicents"),
                num("--penalty-millicents"),
                "--plant",
                "--meter",
            ),
        ),
        (
            "dr-show",
            "show one demand-response event",
            lambda db, a: (demand_response.get_event(db, a.code), 0),
            ("code",),
        ),
        (
            "dr-settle",
            "settle an active event (exit 1 if short of commitment)",
            _settle,
            (
                "code",
                ("--baseline-milli-kwh", {"type": int}),
                ("--actual-milli-kwh", {"type": int}),
                num("--baseline-days", 7),
            ),
        ),
        (
            "dr-report",
            "settled demand-response totals for a period",
            lambda db, a: (demand_response.event_report(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "measure-add",
            "add a carbon abatement measure",
            lambda db, a: (
                abatement.add_measure(
                    db,
                    c.actor_from(a),
                    a.code,
                    a.name,
                    a.category,
                    a.capex_cents,
                    a.lifetime_years,
                    a.abatement_kg,
                    a.annual_opex_cents,
                    a.energy_saved_milli_kwh,
                    a.plant,
                ),
                0,
            ),
            (
                req("--code"),
                req("--name"),
                req("--category"),
                num("--capex-cents"),
                num("--lifetime-years"),
                num("--abatement-kg"),
                num("--annual-opex-cents", 0),
                num("--energy-saved-milli-kwh", 0),
                "--plant",
            ),
        ),
        (
            "measure-show",
            "show one abatement measure",
            lambda db, a: (abatement.get_measure(db, a.code), 0),
            ("code",),
        ),
        (
            "curve",
            "build an abatement cost curve (exit 1 if target missed)",
            _curve,
            (
                req("--code"),
                num("--discount-bps", 800),
                num("--energy-millicents", 15000),
                ("--target-kg", {"type": int}),
            ),
        ),
        (
            "curve-show",
            "show one abatement curve run with its lines",
            lambda db, a: (abatement.get_curve_run(db, a.code), 0),
            ("code",),
        ),
        (
            "dr-capacity",
            "committed demand-response capacity",
            lambda db, a: (demand_response.committed_capacity(db, a.plant), 0),
            ("--plant",),
        ),
        (
            "measure-categories",
            "abatement measures by category",
            lambda db, a: (abatement.category_summary(db), 0),
            (),
        ),
        (
            "plant-report",
            "energy record for one plant",
            lambda db, a: (energy_reports.plant_energy_report(db, a.plant), 0),
            (req("--plant"),),
        ),
        (
            "profile",
            "hour-of-week load profile for a meter",
            lambda db, a: (load_profile.profile_report(db, a.meter, a.start, a.end), 0),
            (req("--meter"), req("--start"), req("--end")),
        ),
        (
            "forecast",
            "replay historical load shape as a forecast",
            lambda db, a: (load_profile.forecast_week(db, a.meter, a.start, a.end, a.weeks), 0),
            (req("--meter"), req("--start"), req("--end"), num("--weeks", 1)),
        ),
        ("audit", "energy findings from recorded data (exit 1 on warn/fail)", _audit, ()),
        (
            "batch-costs",
            "metered utility cost by wash programme",
            lambda db, a: (energy_audit.batch_energy_costs(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
        (
            "scenario",
            "annualised rollup of named runs",
            lambda db, a: (
                energy_scenarios.scenario(
                    db, a.shift_plans, a.heat_runs, a.water_runs, a.dr_events, a.operating_days
                ),
                0,
            ),
            (
                c.defaulted("--shift-plans", ""),
                c.defaulted("--heat-runs", ""),
                c.defaulted("--water-runs", ""),
                c.defaulted("--dr-events", ""),
                num("--operating-days", 300),
            ),
        ),
        (
            "summary",
            "energy headline counts and recorded savings",
            lambda db, a: (energy_reports.energy_summary(db), 0),
            (),
        ),
        (
            "savings",
            "recorded savings created in a period",
            lambda db, a: (energy_reports.savings_report(db, a.period_start, a.period_end), 0),
            (req("--period-start"), req("--period-end")),
        ),
    )
    for verb, status in (
        ("tank-approve", "approved"),
        ("tank-install", "installed"),
        ("tank-retire", "retired"),
    ):
        c.leaf(
            group,
            verb,
            f"mark a reclaim tank {status}",
            c.status_handler(water_reuse.set_tank_status, status),
            "code",
        )
    for verb, status in (
        ("dr-notify", "notified"),
        ("dr-activate", "active"),
        ("dr-cancel", "cancelled"),
    ):
        c.leaf(
            group,
            verb,
            f"mark a demand-response event {status}",
            c.status_handler(demand_response.set_event_status, status),
            "code",
        )
    for verb, status in (
        ("measure-approve", "approved"),
        ("measure-implement", "implemented"),
        ("measure-reject", "rejected"),
    ):
        c.leaf(
            group,
            verb,
            f"mark a abatement measure {status}",
            c.status_handler(abatement.set_measure_status, status),
            "code",
        )
    c.leaf(
        group,
        "tank-list",
        "list reclaim tanks",
        lambda db, a: (water_reuse.list_tanks(db, a.status, a.limit), 0),
        "--status",
        num("--limit", 500),
    )
    c.leaf(
        group,
        "water-list",
        "list water reuse runs",
        lambda db, a: (water_reuse.list_reuse_runs(db, a.limit), 0),
        num("--limit", 500),
    )
    c.leaf(
        group,
        "dr-list",
        "list demand-response events",
        lambda db, a: (demand_response.list_events(db, a.status, a.limit), 0),
        "--status",
        num("--limit", 500),
    )
    c.leaf(
        group,
        "measure-list",
        "list abatement measures",
        lambda db, a: (abatement.list_measures(db, a.status, a.limit), 0),
        "--status",
        num("--limit", 500),
    )
    c.leaf(
        group,
        "curve-list",
        "list abatement curve runs",
        lambda db, a: (abatement.list_curve_runs(db, a.limit), 0),
        num("--limit", 500),
    )
