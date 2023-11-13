"""Rinse-water reclaim loops: tank mass balance and quality limits.

Final-rinse water is clean enough to become next load's pre-wash.
The loop is a tank with a reclaim fraction of rinse outflow, a
treatment stage that removes a fraction of contaminant, and a hard
quality ceiling on tank concentration. Simulation is day-stepped
integer mass balance: contaminant mass is tracked in milli-mg
(litres x milli-mg/L), so concentration never floats. When the tank
would breach its ceiling, blowdown dumps and fresh-refills exactly
enough to return to the ceiling -- that freshwater is charged
against savings, which is the honest cost of a dirty loop. Overflow
and shortfall are reported, never silently absorbed.
"""

from __future__ import annotations

from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError

STATUSES = ("proposed", "approved", "installed", "retired")
TRANSITIONS = {
    "proposed": ("approved", "retired"),
    "approved": ("installed", "retired"),
    "installed": ("retired",),
    "retired": (),
}
_SELECT = (
    "SELECT t.*, p.code AS plant_code FROM reclaim_tanks t LEFT JOIN plants p ON p.id = t.plant_id"
)


def simulate_loop(
    capacity_litres: int,
    reclaim_bps: int,
    removal_bps: int,
    max_conc_milli_mg_l: int,
    days: int,
    rinse_litres: int,
    demand_litres: int,
    inflow_conc_milli_mg_l: int,
    initial_level: int = 0,
    initial_conc_milli_mg_l: int = 0,
) -> dict[str, Any]:
    """Day-stepped tank simulation; pure, exact, fully reported."""
    v.require_int(capacity_litres, "tank capacity (litres)", 1, 10**9)
    arithmetic.require_bps(reclaim_bps, "reclaim fraction (bps)")
    arithmetic.require_bps(removal_bps, "treatment removal (bps)")
    v.require_int(max_conc_milli_mg_l, "quality ceiling (milli-mg/L)", 1, 10**9)
    v.require_int(days, "simulation days", 1, 3650)
    v.require_int(rinse_litres, "rinse outflow (litres/day)", 0, 10**9)
    v.require_int(demand_litres, "demand (litres/day)", 0, 10**9)
    v.require_int(inflow_conc_milli_mg_l, "inflow concentration (milli-mg/L)", 0, 10**9)
    v.require_int(initial_level, "initial level (litres)", 0, capacity_litres)
    v.require_int(initial_conc_milli_mg_l, "initial concentration", 0, 10**9)
    level, mass = initial_level, initial_level * initial_conc_milli_mg_l
    treated_conc = inflow_conc_milli_mg_l * (10000 - removal_bps) // 10000
    rows: list[dict[str, int]] = []
    totals = {
        "reused_litres": 0,
        "freshwater_litres": 0,
        "overflow_litres": 0,
        "blowdown_litres": 0,
        "inflow_litres": 0,
    }
    for day in range(1, days + 1):
        inflow = rinse_litres * reclaim_bps // 10000
        level += inflow
        mass += inflow * treated_conc
        overflow = max(0, level - capacity_litres)
        if overflow:
            # Overflow leaves at tank concentration, mass included.
            mass -= mass * overflow // level
            level -= overflow
        blowdown = 0
        if level and mass > max_conc_milli_mg_l * level:
            # Dump-and-refill: concentration falls in proportion to the
            # fraction replaced with clean water; solve for the ceiling.
            keep = max_conc_milli_mg_l * level * level // mass
            blowdown = level - keep
            mass = mass * keep // level
            # Refill restores level; its litres count as freshwater.
        reused = min(demand_litres, level)
        if level:
            mass -= mass * reused // level
            level -= reused
        freshwater = demand_litres - reused + blowdown
        rows.append(
            {
                "day_index": day,
                "inflow_litres": inflow,
                "reused_litres": reused,
                "freshwater_litres": freshwater,
                "overflow_litres": overflow,
                "blowdown_litres": blowdown,
                "level_litres": level,
                "conc_milli_mg_l": mass // level if level else 0,
            }
        )
        totals["reused_litres"] += reused
        totals["freshwater_litres"] += freshwater
        totals["overflow_litres"] += overflow
        totals["blowdown_litres"] += blowdown
        totals["inflow_litres"] += inflow
    baseline = demand_litres * days
    return {
        **totals,
        "days_rows": rows,
        "baseline_freshwater_litres": baseline,
        "freshwater_saved_litres": baseline - totals["freshwater_litres"],
        "final_level_litres": level,
        "final_conc_milli_mg_l": mass // level if level else 0,
        "treated_conc_milli_mg_l": treated_conc,
    }


def steady_state_conc(
    inflow_conc_milli_mg_l: int, removal_bps: int, reclaim_bps: int, reuse_fraction_bps: int
) -> int | None:
    """Equilibrium tank concentration for a closed reclaim loop.

    Each pass, contaminant returns at ``reclaim x reuse`` of tank
    concentration (post-treatment) plus fresh load; the fixed point
    is load / (1 - return). None when the loop accumulates forever
    (return fraction >= 1), which no tank size can fix.
    """
    arithmetic.require_bps(removal_bps, "treatment removal (bps)")
    arithmetic.require_bps(reclaim_bps, "reclaim fraction (bps)")
    arithmetic.require_bps(reuse_fraction_bps, "reuse fraction (bps)")
    returned = reclaim_bps * reuse_fraction_bps * (10000 - removal_bps)
    if returned >= 10000**3:
        return None
    load = inflow_conc_milli_mg_l * reclaim_bps * (10000 - removal_bps) // 10000
    return arithmetic.round_div(load * 10000**2, 10000**3 - returned)


@mutation
def add_tank(
    db: Database,
    actor: str,
    code: str,
    name: str,
    capacity_litres: int,
    reclaim_bps: int,
    max_conc_milli_mg_l: int,
    treatment_removal_bps: int = 0,
    plant_code: str | None = None,
) -> Row:
    v.require_int(capacity_litres, "tank capacity (litres)", 1, 10**9)
    arithmetic.require_bps(reclaim_bps, "reclaim fraction (bps)")
    arithmetic.require_bps(treatment_removal_bps, "treatment removal (bps)")
    v.require_int(max_conc_milli_mg_l, "quality ceiling (milli-mg/L)", 1, 10**9)
    row_id = ec.insert_coded(
        db,
        "reclaim_tanks",
        "reclaim tank",
        {
            "code": code,
            "plant_id": ec.plant_id_for(db, plant_code),
            "name": v.require_text(name, "tank name"),
            "capacity_litres": capacity_litres,
            "reclaim_bps": reclaim_bps,
            "treatment_removal_bps": treatment_removal_bps,
            "max_conc_milli_mg_l": max_conc_milli_mg_l,
            "status": "proposed",
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    ec.audit(db, actor, "water.tank_add", "reclaim_tank", row_id, {"code": code})
    return get_tank(db, code)


def get_tank(db: Database, code: str) -> Row:
    return ec.get_coded(db, _SELECT + " WHERE t.code = ?", code, "reclaim tank")


def list_tanks(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    where, params = (" WHERE t.status = ?", (cleaned,)) if cleaned else ("", ())
    return db.query(f"{_SELECT}{where} ORDER BY t.code LIMIT ?", (*params, limit))


@mutation
def set_tank_status(db: Database, actor: str, code: str, status: str) -> Row:
    tank = get_tank(db, code)
    ec.move_status(
        db, actor, "reclaim_tanks", "reclaim_tank", "reclaim tank", tank, status, TRANSITIONS
    )
    return get_tank(db, code)


@mutation
def run_reuse_simulation(
    db: Database,
    actor: str,
    code: str,
    tank_code: str,
    days: int,
    rinse_litres_per_day: int,
    demand_litres_per_day: int,
    inflow_conc_milli_mg_l: int,
    initial_level: int = 0,
) -> Row:
    """Simulate a tank over constant daily flows and persist every day."""
    tank = get_tank(db, tank_code)
    if tank["status"] == "retired":
        raise ConflictError(f"reclaim tank {tank_code} is retired")
    if rinse_litres_per_day == 0 and demand_litres_per_day == 0:
        raise ValidationError("a simulation with no inflow and no demand proves nothing")
    result = simulate_loop(
        int(tank["capacity_litres"]),
        int(tank["reclaim_bps"]),
        int(tank["treatment_removal_bps"]),
        int(tank["max_conc_milli_mg_l"]),
        days,
        rinse_litres_per_day,
        demand_litres_per_day,
        inflow_conc_milli_mg_l,
        initial_level,
    )
    run_id = ec.insert_coded(
        db,
        "water_reuse_runs",
        "water reuse run",
        {
            "code": code,
            "tank_id": tank["id"],
            "days": days,
            "rinse_litres_per_day": rinse_litres_per_day,
            "demand_litres_per_day": demand_litres_per_day,
            "inflow_conc_milli_mg_l": inflow_conc_milli_mg_l,
            "reused_litres": result["reused_litres"],
            "freshwater_litres": result["freshwater_litres"],
            "baseline_freshwater_litres": result["baseline_freshwater_litres"],
            "freshwater_saved_litres": result["freshwater_saved_litres"],
            "overflow_litres": result["overflow_litres"],
            "blowdown_litres": result["blowdown_litres"],
            "final_level_litres": result["final_level_litres"],
            "final_conc_milli_mg_l": result["final_conc_milli_mg_l"],
            "actor": actor,
            "created_at": ec.stamp(),
        },
    )
    for row in result["days_rows"]:
        db.execute(
            "INSERT INTO water_reuse_days (run_id, day_index, inflow_litres,"
            " reused_litres, freshwater_litres, overflow_litres, blowdown_litres,"
            " level_litres, conc_milli_mg_l) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                row["day_index"],
                row["inflow_litres"],
                row["reused_litres"],
                row["freshwater_litres"],
                row["overflow_litres"],
                row["blowdown_litres"],
                row["level_litres"],
                row["conc_milli_mg_l"],
            ),
        )
    ec.audit(
        db,
        actor,
        "water.simulate",
        "water_reuse_run",
        run_id,
        {"tank": tank_code, "saved_litres": result["freshwater_saved_litres"]},
    )
    return get_reuse_run(db, code)


def get_reuse_run(db: Database, code: str) -> Row:
    run = ec.get_coded(
        db,
        "SELECT r.*, t.code AS tank_code FROM water_reuse_runs r"
        " JOIN reclaim_tanks t ON t.id = r.tank_id WHERE r.code = ?",
        code,
        "water reuse run",
    )
    run["days_rows"] = db.query(
        "SELECT * FROM water_reuse_days WHERE run_id = ? ORDER BY day_index", (run["id"],)
    )
    return run


def list_reuse_runs(db: Database, limit: int = 500) -> list[Row]:
    return ec.list_rows(db, "water_reuse_runs", limit, None, ())


def loop_economics(
    freshwater_saved_litres: int,
    water_millicents_per_litre: int,
    sewer_millicents_per_litre: int = 0,
) -> dict[str, int]:
    """Value of saved freshwater: supply plus avoided sewer discharge."""
    v.require_int(water_millicents_per_litre, "water price (millicents/litre)", 0, 10**6)
    v.require_int(sewer_millicents_per_litre, "sewer price (millicents/litre)", 0, 10**6)
    combined = water_millicents_per_litre + sewer_millicents_per_litre
    return {
        "freshwater_saved_litres": freshwater_saved_litres,
        "combined_millicents_per_litre": combined,
        "saving_cents": arithmetic.round_div(freshwater_saved_litres * combined, 1000),
    }


def reclaim_sensitivity(
    capacity_litres: int,
    removal_bps: int,
    max_conc: int,
    days: int,
    rinse_litres: int,
    demand_litres: int,
    inflow_conc: int,
    reclaim_steps: tuple[int, ...],
) -> list[dict[str, int]]:
    """Freshwater saved across reclaim fractions, quality held constant.

    Saving rises then falls: past the point where blowdown and
    overflow dominate, reclaiming more rinse water costs freshwater.
    The peak of this table is the design point.
    """
    rows: list[dict[str, int]] = []
    for bps in reclaim_steps:
        result = simulate_loop(
            capacity_litres,
            bps,
            removal_bps,
            max_conc,
            days,
            rinse_litres,
            demand_litres,
            inflow_conc,
        )
        rows.append(
            {
                "reclaim_bps": bps,
                "freshwater_saved_litres": int(result["freshwater_saved_litres"]),
                "blowdown_litres": int(result["blowdown_litres"]),
                "overflow_litres": int(result["overflow_litres"]),
            }
        )
    return rows


def days_until_ceiling(
    capacity_litres: int,
    reclaim_bps: int,
    removal_bps: int,
    max_conc: int,
    rinse_litres: int,
    demand_litres: int,
    inflow_conc: int,
    horizon_days: int = 365,
) -> int | None:
    """First day blowdown would trigger, or None within the horizon."""
    result = simulate_loop(
        capacity_litres,
        reclaim_bps,
        removal_bps,
        max_conc,
        horizon_days,
        rinse_litres,
        demand_litres,
        inflow_conc,
    )
    for row in result["days_rows"]:
        if row["blowdown_litres"] > 0:
            return int(row["day_index"])
    return None


def recommend_capacity(
    reclaim_bps: int,
    removal_bps: int,
    max_conc: int,
    days: int,
    rinse_litres: int,
    demand_litres: int,
    inflow_conc: int,
    capacities: tuple[int, ...],
) -> dict[str, Any]:
    """Smallest candidate tank capturing (nearly) the best saving.

    Bigger tanks overflow less but cost more and hold water longer;
    the recommendation is the smallest capacity within 1% of the
    best freshwater saving across candidates.
    """
    if not capacities:
        raise ValidationError("at least one candidate capacity is required")
    rows = []
    for capacity in sorted(set(capacities)):
        result = simulate_loop(
            capacity,
            reclaim_bps,
            removal_bps,
            max_conc,
            days,
            rinse_litres,
            demand_litres,
            inflow_conc,
        )
        rows.append(
            {
                "capacity_litres": capacity,
                "freshwater_saved_litres": int(result["freshwater_saved_litres"]),
                "overflow_litres": int(result["overflow_litres"]),
            }
        )
    best = max(int(row["freshwater_saved_litres"]) for row in rows)
    threshold = best - abs(best) // 100
    chosen = next(row for row in rows if int(row["freshwater_saved_litres"]) >= threshold)
    return {
        "candidates": rows,
        "best_saved_litres": best,
        "recommended_capacity_litres": chosen["capacity_litres"],
    }


def achieved_reuse_bps(result: dict[str, Any]) -> int:
    """Share of demand met by reclaim in a simulation result."""
    baseline = int(result["baseline_freshwater_litres"])
    if baseline <= 0:
        return 0
    return int(result["reused_litres"]) * 10000 // baseline


def contaminant_load_kg(litres: int, conc_milli_mg_l: int) -> int:
    """Contaminant mass in kg x1000 (grams): litres x milli-mg/L = milli-mg."""
    v.require_int(litres, "litres", 0, 10**12)
    v.require_int(conc_milli_mg_l, "concentration (milli-mg/L)", 0, 10**9)
    return arithmetic.round_div(litres * conc_milli_mg_l, 1_000_000)
