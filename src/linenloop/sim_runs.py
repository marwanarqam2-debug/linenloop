"""Simulation runs: executing scenarios and comparing outcomes.

A run is one execution of a scenario, with the summary stored as
JSON so the number behind a decision can be re-read months later.
A run whose engine refuses its inputs (a contract that no longer
exists, a load that fits no machine) is recorded as ``failed`` with
the reason, not rolled back: the failed attempt is itself audit
evidence, and the CLI reports it with exit status 1.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.capacity_variants import capacity_for_plant
from linenloop.contract_sim import ContractSimParams, simulate_contract_db
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import LinenloopError, StateError
from linenloop.montecarlo import demand_simulation, loss_simulation
from linenloop.plant_arrivals import simulate_plant_db
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.sim_scenarios import RUN_STATUSES, get_scenario


def _run_engine(db: Database, scenario: Row, seed: int) -> dict[str, Any]:
    kind = str(scenario["kind"])
    params: dict[str, Any] = dict(scenario["params"])
    plant_code = str(scenario["plant_code"]) if scenario["plant_code"] else ""
    if kind == "plant":
        return simulate_plant_db(
            db,
            plant_code,
            int(params["days"]),
            int(params["jobs_per_day"]),
            int(params["load_grams"]),
            str(params["program"]),
            seed=seed,
            poisson=bool(params["poisson"]),
            turnaround_minutes=int(params["turnaround_minutes"]),
            start_weekday=int(params["start_weekday"]),
        )
    if kind == "capacity":
        shift = int(params["shift_minutes"]) or None
        return capacity_for_plant(
            db,
            plant_code,
            int(params["demand_grams_per_day"]),
            str(params["program"]),
            shift_minutes=shift,
            machine_monthly_cost_cents=int(params["machine_monthly_cost_cents"]),
            operating_days_per_month=int(params["operating_days_per_month"]),
            outsource_cents_per_kg=int(params["outsource_cents_per_kg"]),
            shift_extension_cost_cents_per_hour=int(params["shift_extension_cost_cents_per_hour"]),
            max_unmet_bps=int(params["max_unmet_bps"]),
            target_utilisation_bps=int(params["target_utilisation_bps"]),
        )
    if kind == "profitability":
        return simulate_contract_db(
            db,
            str(params["contract_code"]),
            ContractSimParams(
                **{key: int(params[key]) for key in ContractSimParams.__dataclass_fields__}
            ),
        )
    # montecarlo
    if params["mc_kind"] == "demand":
        return demand_simulation(
            int(params["mean_per_day"]),
            int(params["stdev_per_day"]),
            days=int(params["days"]),
            trials=int(params["trials"]),
            seed=seed,
            distribution=str(params["distribution"]),
        )
    return loss_simulation(
        int(params["pieces"]),
        int(params["monthly_loss_bps"]),
        int(params["replacement_cents"]),
        months=int(params["months"]),
        trials=int(params["trials"]),
        seed=seed,
    )


@mutation
def run_scenario(
    db: Database,
    actor: str,
    scenario_code: str,
    run_code: str,
    *,
    seed: int | None = None,
) -> Row:
    """Execute a scenario and persist the run, done or failed.

    The seed defaults to the scenario's; overriding it is how a planner
    checks that a conclusion is not an artefact of one random draw,
    and the run records which seed actually produced its summary.
    """
    run_code = v.require_code(run_code, "run code")
    scenario = get_scenario(db, scenario_code)
    if scenario["status"] == "archived":
        raise StateError(f"scenario {scenario_code} is archived; reactivate it to run")
    ensure_new_code(db, "sim_runs", run_code, "run")
    run_seed = int(scenario["seed"]) if seed is None else v.require_int(seed, "seed")
    started = utc_now()
    status = "done"
    try:
        summary = _run_engine(db, scenario, run_seed)
    except LinenloopError as exc:
        status = "failed"
        summary = {"error": exc.message, "error_code": exc.code}
    finished = utc_now()
    cursor = db.execute(
        "INSERT INTO sim_runs (code, scenario_id, seed, started_at, finished_at,"
        " status, summary_json, actor) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            run_code,
            scenario["id"],
            run_seed,
            started,
            finished,
            status,
            json.dumps(summary, sort_keys=True),
            actor,
        ),
    )
    db.audit(
        actor,
        "sim.run",
        "sim_run",
        int(cursor.lastrowid or 0),
        {"code": run_code, "scenario": scenario_code, "status": status, "seed": run_seed},
    )
    return get_run(db, run_code)


def _decode_run(row: Row) -> Row:
    row["summary"] = json.loads(str(row.pop("summary_json")))
    return row


def get_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT r.*, s.code AS scenario_code, s.kind AS scenario_kind"
        " FROM sim_runs r JOIN sim_scenarios s ON s.id = r.scenario_id"
        " WHERE r.code = ?",
        code,
        "run",
        "run code",
    )
    return _decode_run(row)


def list_runs(
    db: Database,
    scenario_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, RUN_STATUSES)
    scenario_id: int | None = None
    if scenario_code is not None:
        scenario_id = int(get_scenario(db, scenario_code)["id"])
    rows = list_coded(db, "sim_runs", limit, ("scenario_id", scenario_id), ("status", status))
    scenarios = {
        int(row["id"]): (str(row["code"]), str(row["kind"]))
        for row in db.query("SELECT id, code, kind FROM sim_scenarios")
    }
    for row in rows:
        _decode_run(row)
        code, kind = scenarios.get(int(row["scenario_id"]), ("", ""))
        row["scenario_code"] = code
        row["scenario_kind"] = kind
    return rows


def _flatten(summary: dict[str, Any], prefix: str = "") -> dict[str, int]:
    """Numeric leaves of a summary, keyed by dotted path.

    Lists of row dicts key by their identity field (machine, variant,
    month...) so the same machine compares across runs even if row
    order changes; bare scalar lists are skipped as unlabelled.
    """
    flat: dict[str, int] = {}
    identity_keys = ("machine", "variant", "program", "month", "week_offset", "factor_bps")
    for key, value in summary.items():
        path = f"{prefix}.{key}" if prefix else key
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            flat[path] = value
        elif isinstance(value, dict):
            flat.update(_flatten(value, path))
        elif isinstance(value, list):
            for entry in value:
                if not isinstance(entry, dict):
                    continue
                identity = next((str(entry[k]) for k in identity_keys if k in entry), None)
                if identity is not None:
                    flat.update(_flatten(entry, f"{path}[{identity}]"))
    return flat


def compare_runs(db: Database, run_a_code: str, run_b_code: str) -> dict[str, Any]:
    """Delta table over the numeric metrics two runs share.

    Metrics present in only one run are listed separately rather than
    compared against an invented zero.
    """
    run_a = get_run(db, run_a_code)
    run_b = get_run(db, run_b_code)
    flat_a = _flatten(dict(run_a["summary"]))
    flat_b = _flatten(dict(run_b["summary"]))
    rows: list[dict[str, Any]] = []
    for metric in sorted(set(flat_a) & set(flat_b)):
        a_value, b_value = flat_a[metric], flat_b[metric]
        rows.append(
            {
                "metric": metric,
                "a": a_value,
                "b": b_value,
                "delta": b_value - a_value,
                "delta_bps": ((b_value - a_value) * 10000 // abs(a_value) if a_value else None),
            }
        )
    return {
        "run_a": run_a_code,
        "run_b": run_b_code,
        "scenario_a": run_a["scenario_code"],
        "scenario_b": run_b["scenario_code"],
        "metrics": rows,
        "only_in_a": sorted(set(flat_a) - set(flat_b)),
        "only_in_b": sorted(set(flat_b) - set(flat_a)),
    }
