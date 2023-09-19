"""Simulation command group: sim (scenarios, ad-hoc runs, planning).

Ad-hoc leaves take numeric flags; persisted scenarios take repeatable
``--param key=value`` pairs, parsed strictly (integers stay integers,
duplicates are refused) and validated again by the domain allowlist.
Negative answers exit 1: late/unfinished plant jobs, unmet capacity,
negative NPV, an over-capacity plant, a poor backtest, a failed run.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from linenloop import (
    capacity_variants,
    contract_sim,
    demand_scenarios,
    montecarlo,
    planning_reports,
    plant_arrivals,
    sim_runs,
    sim_scenarios,
)
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS
_INT_RE = re.compile(r"^-?\d+$")
# --param may repeat; argparse append collects the pairs in order.
PARAMS = ("--param", {"action": "append", "default": [], "metavar": "KEY=VALUE"})


def parse_params(pairs: list[str] | None) -> dict[str, Any]:
    """Parse ``key=value`` pairs; ints strictly, duplicates refused."""
    params: dict[str, Any] = {}
    for pair in pairs or []:
        key, separator, value = pair.partition("=")
        key = key.strip()
        if not separator or not key or not value.strip():
            raise ValidationError(f"--param entries look like key=value: {pair!r}")
        if key in params:
            raise ValidationError(f"--param names {key} twice")
        cleaned = value.strip()
        params[key] = int(cleaned) if _INT_RE.match(cleaned) else cleaned
    return params


def _scenario_add(db: Database, a: Args) -> Result:
    return sim_scenarios.create_scenario(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.kind,
        parse_params(a.param),
        seed=a.seed,
        plant_code=a.plant,
    ), 0


def _scenario_list(db: Database, a: Args) -> Result:
    return sim_scenarios.list_scenarios(db, a.kind, a.status, a.limit), 0


def _scenario_show(db: Database, a: Args) -> Result:
    return sim_scenarios.get_scenario(db, a.code), 0


def _scenario_clone(db: Database, a: Args) -> Result:
    return sim_scenarios.clone_scenario(
        db,
        c.actor_from(a),
        a.code,
        a.new_code,
        parse_params(a.param),
        name=a.name,
        seed=a.seed,
    ), 0


def _scenario_archive(db: Database, a: Args) -> Result:
    return sim_scenarios.set_scenario_status(db, c.actor_from(a), a.code, "archived"), 0


def _scenario_run(db: Database, a: Args) -> Result:
    result = sim_runs.run_scenario(db, c.actor_from(a), a.code, a.run_code, seed=a.seed)
    return result, 0 if result["status"] == "done" else 1


def _run_list(db: Database, a: Args) -> Result:
    return sim_runs.list_runs(db, a.scenario, a.status, a.limit), 0


def _run_compare(db: Database, a: Args) -> Result:
    return sim_runs.compare_runs(db, a.run_a, a.run_b), 0


def _plant_run(db: Database, a: Args) -> Result:
    result = plant_arrivals.simulate_plant_db(
        db,
        a.plant,
        a.days,
        a.jobs_per_day,
        a.load_grams,
        a.program,
        seed=a.seed,
        poisson=bool(a.poisson),
        turnaround_minutes=a.turnaround_minutes,
        start_weekday=a.start_weekday,
    )
    negative = result["late_jobs"] or result["jobs_unfinished"]
    return result, 1 if negative else 0


def _capacity(db: Database, a: Args) -> Result:
    result = capacity_variants.capacity_for_plant(
        db,
        a.plant,
        a.demand_grams_per_day,
        a.program,
        shift_minutes=a.shift_minutes or None,
        machine_monthly_cost_cents=a.machine_monthly_cost_cents,
        operating_days_per_month=a.operating_days,
        outsource_cents_per_kg=a.outsource_cents_per_kg,
        shift_extension_cost_cents_per_hour=a.extension_cost_cents_per_hour,
        max_unmet_bps=a.max_unmet_bps,
        target_utilisation_bps=a.target_utilisation_bps,
    )
    return result, 1 if result["recommendation"] is None else 0


def _contract(db: Database, a: Args) -> Result:
    result = contract_sim.simulate_contract_db(
        db,
        a.contract,
        contract_sim.ContractSimParams(
            horizon_months=a.horizon_months,
            exchange_bps=a.exchange_bps,
            wash_cents_per_kg=a.wash_cents_per_kg,
            transport_cents_per_drop=a.transport_cents_per_drop,
            loss_bps_monthly=a.loss_bps_monthly,
            labour_minutes_per_drop=a.labour_minutes_per_drop,
            labour_cents_per_hour=a.labour_cents_per_hour,
            price_escalation_bps_year=a.escalation_bps,
            volume_growth_bps_year=a.growth_bps,
            discount_bps_monthly=a.discount_bps_monthly,
            upfront_cents=a.upfront_cents,
        ),
    )
    return result, 1 if result["npv_cents"] < 0 else 0


def _montecarlo_loss(db: Database, a: Args) -> Result:
    return montecarlo.loss_simulation(
        a.pieces,
        a.monthly_loss_bps,
        a.replacement_cents,
        months=a.months,
        trials=a.trials,
        seed=a.seed,
    ), 0


def _montecarlo_demand(db: Database, a: Args) -> Result:
    return montecarlo.demand_simulation(
        a.mean_per_day,
        a.stdev_per_day,
        days=a.days,
        trials=a.trials,
        seed=a.seed,
        distribution=a.distribution,
    ), 0


def _backtest(db: Database, a: Args) -> Result:
    result = demand_scenarios.backtest_db(db, a.contract, a.item, a.holdout_weeks)
    mape = result["mape_bps"]
    return result, 1 if mape is not None and mape > 2000 else 0


def _demand_paths(db: Database, a: Args) -> Result:
    return demand_scenarios.demand_paths_db(
        db, a.contract, a.item, a.horizon_weeks, paths=a.paths, seed=a.seed
    ), 0


def _headroom(db: Database, a: Args) -> Result:
    rows = planning_reports.capacity_headroom(db, a.period_start, a.period_end)
    return rows, 1 if any(row["headroom_status"] == "over" for row in rows) else 0


def _bottlenecks(db: Database, a: Args) -> Result:
    return planning_reports.bottleneck_ranking(db, a.limit), 0


def _overview(db: Database, a: Args) -> Result:
    result = planning_reports.planning_overview(db, a.period_start, a.period_end)
    return result, 1 if result["plants_over_capacity"] else 0


def register(groups: SubParsers) -> None:
    g = c.add_group(groups, "sim", "simulation scenarios and planning")
    c.register_table(
        g,
        {
            "scenario-add": (
                "store a simulation scenario (--param key=value, repeatable)",
                _scenario_add,
                (
                    req("--code"),
                    req("--name"),
                    req("--kind"),
                    "--plant",
                    int_arg("--seed", 1),
                    PARAMS,
                ),
            ),
            "scenario-list": (
                "list simulation scenarios",
                _scenario_list,
                ("--kind", "--status", LIMIT),
            ),
            "scenario-show": ("show one scenario", _scenario_show, ("code",)),
            "scenario-clone": (
                "clone a scenario with --param overrides",
                _scenario_clone,
                (
                    "code",
                    req("--new-code"),
                    "--name",
                    ("--seed", {"type": int, "default": None}),
                    PARAMS,
                ),
            ),
            "scenario-archive": (
                "archive a scenario (it can no longer run)",
                _scenario_archive,
                ("code",),
            ),
            "scenario-run": (
                "run a scenario and store the run (exit 1 when it fails)",
                _scenario_run,
                ("code", req("--run-code"), ("--seed", {"type": int, "default": None})),
            ),
            "run-list": (
                "list simulation runs",
                _run_list,
                ("--scenario", "--status", LIMIT),
            ),
            "compare": (
                "delta table between two runs",
                _run_compare,
                (req("--run-a"), req("--run-b")),
            ),
            "plant-run": (
                "ad-hoc plant simulation (exit 1 on late/unfinished jobs)",
                _plant_run,
                (
                    req("--plant"),
                    int_arg("--days", 7),
                    int_arg("--jobs-per-day", 20),
                    int_arg("--load-grams", 50000),
                    dft("--program", "standard"),
                    int_arg("--seed", 1),
                    int_arg("--poisson", 0),
                    int_arg("--turnaround-minutes", 720),
                    int_arg("--start-weekday", 0),
                ),
            ),
            "capacity": (
                "capacity what-if for a plant (exit 1 when no variant is feasible)",
                _capacity,
                (
                    req("--plant"),
                    int_arg("--demand-grams-per-day"),
                    dft("--program", "standard"),
                    int_arg("--shift-minutes", 0),
                    int_arg("--machine-monthly-cost-cents", 0),
                    int_arg("--operating-days", 26),
                    int_arg("--outsource-cents-per-kg", 0),
                    int_arg("--extension-cost-cents-per-hour", 0),
                    int_arg("--max-unmet-bps", 0),
                    int_arg("--target-utilisation-bps", 8500),
                ),
            ),
            "contract": (
                "contract profitability projection (exit 1 on negative NPV)",
                _contract,
                (
                    req("--contract"),
                    int_arg("--horizon-months", 12),
                    int_arg("--exchange-bps", 5000),
                    int_arg("--wash-cents-per-kg", 0),
                    int_arg("--transport-cents-per-drop", 0),
                    int_arg("--loss-bps-monthly", 0),
                    int_arg("--labour-minutes-per-drop", 0),
                    int_arg("--labour-cents-per-hour", 0),
                    int_arg("--escalation-bps", 0),
                    int_arg("--growth-bps", 0),
                    int_arg("--discount-bps-monthly", 0),
                    int_arg("--upfront-cents", 0),
                ),
            ),
            "montecarlo-loss": (
                "Monte Carlo loss-cost distribution",
                _montecarlo_loss,
                (
                    int_arg("--pieces"),
                    int_arg("--monthly-loss-bps"),
                    int_arg("--replacement-cents"),
                    int_arg("--months", 12),
                    int_arg("--trials", 2000),
                    int_arg("--seed", 1),
                ),
            ),
            "montecarlo-demand": (
                "Monte Carlo demand distribution",
                _montecarlo_demand,
                (
                    int_arg("--mean-per-day"),
                    int_arg("--stdev-per-day"),
                    int_arg("--days", 30),
                    int_arg("--trials", 2000),
                    int_arg("--seed", 1),
                    dft("--distribution", "normal"),
                ),
            ),
            "backtest": (
                "demand forecast backtest (exit 1 when MAPE exceeds 20%)",
                _backtest,
                (req("--contract"), req("--item"), int_arg("--holdout-weeks", 4)),
            ),
            "demand-paths": (
                "seeded future weekly demand paths from history",
                _demand_paths,
                (
                    req("--contract"),
                    req("--item"),
                    int_arg("--horizon-weeks", 12),
                    int_arg("--paths", 200),
                    int_arg("--seed", 1),
                ),
            ),
            "headroom": (
                "delivered kg versus plant capacity (exit 1 when over)",
                _headroom,
                PERIOD,
            ),
            "bottlenecks": (
                "machine bottleneck ranking across stored runs",
                _bottlenecks,
                (LIMIT,),
            ),
            "overview": (
                "planning overview: headroom, bottlenecks, scenarios",
                _overview,
                PERIOD,
            ),
        },
    )
