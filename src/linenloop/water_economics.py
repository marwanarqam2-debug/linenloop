"""Water-reuse economics: savings, sensitivity, sizing, load.

Split from :mod:`linenloop.water_reuse` at the analysis seam: the
mass-balance simulation and what it is worth change separately.
"""

from __future__ import annotations

from typing import Any

from linenloop import arithmetic
from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.water_reuse import simulate_loop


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
