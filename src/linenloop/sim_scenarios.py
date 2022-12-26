"""Persisted simulation scenarios and runs.

Engines are pure; this module is the only place simulation touches the
database. A scenario is a named, seeded parameter set for one engine
kind; a run is one execution of it, with the summary stored as JSON so
the number behind a decision can be re-read months later. Parameters
are validated against a per-kind allowlist with ranges -- an unknown
key is refused, never ignored, because a mistyped ``load_gram`` that
silently falls back to the default produces a confident wrong answer.

A run whose engine refuses its inputs (a contract that no longer
exists, a load that fits no machine) is recorded as ``failed`` with
the reason, not rolled back: the failed attempt is itself audit
evidence, and the CLI reports it with exit status 1.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.capacity_whatif import capacity_for_plant
from linenloop.contract_sim import simulate_contract_db
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import LinenloopError, StateError, ValidationError
from linenloop.items import WASH_PROGRAMS
from linenloop.montecarlo import demand_simulation, loss_simulation
from linenloop.plant_arrivals import simulate_plant_db
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, list_coded

SCENARIO_KINDS = ("plant", "capacity", "profitability", "montecarlo")
SCENARIO_STATUSES = ("active", "archived")
RUN_STATUSES = ("done", "failed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("archived",),
    "archived": ("active",),
}

# Per-kind parameter allowlists: int params as (default, min, max),
# string params as (default, choices-or-None). Defaults are filled in
# at creation so a stored scenario is self-describing.
_INT_PARAMS: dict[str, dict[str, tuple[int, int, int]]] = {
    "plant": {
        "days": (7, 1, 366),
        "jobs_per_day": (20, 0, 10000),
        "load_grams": (50000, 1, 100000000),
        "turnaround_minutes": (720, 1, 43200),
        "poisson": (0, 0, 1),
        "start_weekday": (0, 0, 6),
    },
    "capacity": {
        "demand_grams_per_day": (1000000, 0, 10**12),
        "shift_minutes": (0, 0, 1440),  # 0 = derive from recorded shifts
        "machine_monthly_cost_cents": (0, 0, 10**12),
        "operating_days_per_month": (26, 1, 31),
        "outsource_cents_per_kg": (0, 0, 10**9),
        "shift_extension_cost_cents_per_hour": (0, 0, 10**9),
        "max_unmet_bps": (0, 0, 10000),
        "target_utilisation_bps": (8500, 1, 10000),
    },
    "profitability": {
        "horizon_months": (12, 1, 120),
        "exchange_bps": (5000, 1, 10000),
        "wash_cents_per_kg": (0, 0, 10**9),
        "transport_cents_per_drop": (0, 0, 10**9),
        "loss_bps_monthly": (0, 0, 10000),
        "labour_minutes_per_drop": (0, 0, 100000),
        "labour_cents_per_hour": (0, 0, 10**9),
        "price_escalation_bps_year": (0, -9000, 100000),
        "volume_growth_bps_year": (0, -9000, 100000),
        "discount_bps_monthly": (0, 0, 10000),
        "upfront_cents": (0, 0, 10**12),
    },
    "montecarlo": {
        "pieces": (1000, 1, 1000000),
        "monthly_loss_bps": (100, 0, 10000),
        "replacement_cents": (2000, 0, 10**9),
        "months": (12, 1, 120),
        "trials": (2000, 1, 200000),
        "mean_per_day": (1000, 0, 10**12),
        "stdev_per_day": (200, 0, 10**12),
        "days": (30, 1, 3660),
    },
}
_STR_PARAMS: dict[str, dict[str, tuple[str, tuple[str, ...] | None]]] = {
    "plant": {"program": ("standard", WASH_PROGRAMS)},
    "capacity": {"program": ("standard", WASH_PROGRAMS)},
    "profitability": {"contract_code": ("", None)},
    "montecarlo": {
        "mc_kind": ("loss", ("loss", "demand")),
        "distribution": ("normal", ("normal", "lognormal")),
    },
}


def allowed_params(kind: str) -> list[str]:
    """Parameter names a scenario kind accepts, sorted."""
    kind = v.require_choice(kind, SCENARIO_KINDS, "scenario kind")
    return sorted({*_INT_PARAMS[kind], *_STR_PARAMS[kind]})


def validate_params(kind: str, params: dict[str, Any]) -> dict[str, Any]:
    """Clean ``params`` against the kind allowlist, filling defaults."""
    kind = v.require_choice(kind, SCENARIO_KINDS, "scenario kind")
    unknown = sorted(set(params) - set(allowed_params(kind)))
    if unknown:
        raise ValidationError(
            f"unknown {kind} parameter(s): {', '.join(unknown)}"
            f" (allowed: {', '.join(allowed_params(kind))})"
        )
    cleaned: dict[str, Any] = {}
    for name, (default, minimum, maximum) in _INT_PARAMS[kind].items():
        value = params.get(name, default)
        # bool is an int subclass; True is not a load in grams.
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"parameter {name} must be an integer: {value!r}")
        cleaned[name] = v.require_int(value, f"parameter {name}", minimum, maximum)
    for name, (text_default, choices) in _STR_PARAMS[kind].items():
        text_value = params.get(name, text_default)
        if not isinstance(text_value, str):
            raise ValidationError(f"parameter {name} must be text: {text_value!r}")
        cleaned[name] = (
            v.require_choice(text_value, choices, f"parameter {name}")
            if choices
            else text_value.strip()
        )
    if kind == "profitability":
        if not cleaned["contract_code"]:
            raise ValidationError("profitability scenarios need a contract_code parameter")
        cleaned["contract_code"] = v.require_code(str(cleaned["contract_code"]), "contract code")
    return cleaned


@mutation
def create_scenario(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    params: dict[str, Any] | None = None,
    *,
    seed: int = 1,
    plant_code: str | None = None,
) -> Row:
    """Store a named scenario; plant/capacity kinds need a plant."""
    code = v.require_code(code, "scenario code")
    kind = v.require_choice(kind, SCENARIO_KINDS, "scenario kind")
    v.require_int(seed, "seed")
    cleaned = validate_params(kind, dict(params or {}))
    if kind in ("plant", "capacity") and not plant_code:
        raise ValidationError(f"{kind} scenarios need a plant")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "sim_scenarios", code, "scenario")
    cursor = db.execute(
        "INSERT INTO sim_scenarios (code, name, plant_id, kind, params_json, seed,"
        " status, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            plant_id,
            kind,
            json.dumps(cleaned, sort_keys=True),
            seed,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "sim.scenario.create",
        "sim_scenario",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "seed": seed},
    )
    return get_scenario(db, code)


def _decode_scenario(row: Row) -> Row:
    row["params"] = json.loads(str(row.pop("params_json")))
    return row


def get_scenario(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT s.*, p.code AS plant_code FROM sim_scenarios s"
        " LEFT JOIN plants p ON p.id = s.plant_id WHERE s.code = ?",
        code,
        "scenario",
        "scenario code",
    )
    return _decode_scenario(row)


def list_scenarios(
    db: Database,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if kind is not None:
        kind = v.require_choice(kind, SCENARIO_KINDS, "scenario kind")
    status = v.check_listing(limit, status, SCENARIO_STATUSES)
    rows = list_coded(db, "sim_scenarios", limit, ("kind", kind), ("status", status))
    plant_codes = {
        int(row["id"]): str(row["code"]) for row in db.query("SELECT id, code FROM plants")
    }
    for row in rows:
        _decode_scenario(row)
        plant_id = row.get("plant_id")
        row["plant_code"] = plant_codes.get(int(plant_id)) if plant_id else None
    return rows


@mutation
def set_scenario_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, SCENARIO_STATUSES, "status")
    scenario = get_scenario(db, code)
    check_transition(str(scenario["status"]), status, _TRANSITIONS, "scenario", code)
    db.execute("UPDATE sim_scenarios SET status = ? WHERE id = ?", (status, scenario["id"]))
    db.audit(
        actor,
        "sim.scenario.status",
        "sim_scenario",
        int(scenario["id"]),
        {"code": code, "to": status},
    )
    return get_scenario(db, code)


@mutation
def clone_scenario(
    db: Database,
    actor: str,
    source_code: str,
    new_code: str,
    overrides: dict[str, Any] | None = None,
    *,
    name: str | None = None,
    seed: int | None = None,
) -> Row:
    """Copy a scenario with parameter overrides (unknown keys refused)."""
    source = get_scenario(db, source_code)
    merged = {**dict(source["params"]), **dict(overrides or {})}
    return create_scenario(
        db,
        actor,
        new_code,
        name or f"{source['name']} (clone)",
        str(source["kind"]),
        merged,
        seed=int(source["seed"]) if seed is None else seed,
        plant_code=str(source["plant_code"]) if source["plant_code"] else None,
    )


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
            horizon_months=int(params["horizon_months"]),
            exchange_bps=int(params["exchange_bps"]),
            wash_cents_per_kg=int(params["wash_cents_per_kg"]),
            transport_cents_per_drop=int(params["transport_cents_per_drop"]),
            loss_bps_monthly=int(params["loss_bps_monthly"]),
            labour_minutes_per_drop=int(params["labour_minutes_per_drop"]),
            labour_cents_per_hour=int(params["labour_cents_per_hour"]),
            price_escalation_bps_year=int(params["price_escalation_bps_year"]),
            volume_growth_bps_year=int(params["volume_growth_bps_year"]),
            discount_bps_monthly=int(params["discount_bps_monthly"]),
            upfront_cents=int(params["upfront_cents"]),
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
