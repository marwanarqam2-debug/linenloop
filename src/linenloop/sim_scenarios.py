"""Persisted simulation scenarios: named, seeded parameter sets.

Engines are pure; scenarios and their runs are where simulation
touches the database. A scenario is a named, seeded parameter set
for one engine kind, validated against a per-kind allowlist with
ranges -- an unknown key is refused, never ignored, because a
mistyped ``load_gram`` that silently falls back to the default
produces a confident wrong answer. Executing scenarios lives in
:mod:`linenloop.sim_runs`.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.items import WASH_PROGRAMS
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
