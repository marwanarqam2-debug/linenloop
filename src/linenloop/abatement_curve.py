"""Abatement curve arithmetic: pure cost-per-tonne ranking."""

from __future__ import annotations

from fractions import Fraction
from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Row


def capital_recovery_cents(capex_cents: int, lifetime_years: int, discount_bps: int) -> int:
    """Annualised capex via CRF = r(1+r)^n / ((1+r)^n - 1), exact."""
    v.require_int(lifetime_years, "lifetime years", 1, 100)
    arithmetic.require_bps(discount_bps, "discount rate (bps)", 50000)
    if discount_bps == 0:
        return arithmetic.round_div(capex_cents, lifetime_years)
    rate = Fraction(discount_bps, 10000)
    growth = (1 + rate) ** lifetime_years
    annual = Fraction(capex_cents) * rate * growth / (growth - 1)
    return arithmetic.round_div(annual.numerator, annual.denominator)


def annual_cost_cents(measure: Row, discount_bps: int, energy_millicents_per_kwh: int) -> int:
    """Net annual cost: annualised capex + opex - energy saving value."""
    v.require_int(energy_millicents_per_kwh, "energy price (millicents/kWh)", 0, 10**9)
    return (
        capital_recovery_cents(
            int(measure["capex_cents"]), int(measure["lifetime_years"]), discount_bps
        )
        + int(measure["annual_opex_cents"])
        - ec.energy_cost_cents(
            int(measure["energy_saved_milli_kwh_per_year"]), energy_millicents_per_kwh
        )
    )


def cents_per_tonne(annual_cost: int, abatement_kg: int) -> int:
    """Signed MAC: cents per tonne CO2e (kg are milli-tonnes)."""
    v.require_int(abatement_kg, "abatement (kg/year)", 1, 10**12)
    return arithmetic.round_div(annual_cost * 1000, abatement_kg)


def build_curve(
    measures: list[Row],
    discount_bps: int,
    energy_millicents_per_kwh: int,
    target_kg: int | None = None,
) -> dict[str, Any]:
    """Rank measures and walk the curve; pure given measure rows."""
    if target_kg is not None:
        v.require_int(target_kg, "target (kg)", 1, 10**12)
    lines: list[dict[str, Any]] = []
    for measure in measures:
        cost = annual_cost_cents(measure, discount_bps, energy_millicents_per_kwh)
        lines.append(
            {
                "measure_code": measure["code"],
                "measure_id": measure["id"],
                "annual_cost_cents": cost,
                "cents_per_tonne": cents_per_tonne(cost, int(measure["abatement_kg_per_year"])),
                "abatement_kg": int(measure["abatement_kg_per_year"]),
                "capex_cents": int(measure["capex_cents"]),
                "selected": 0,
            }
        )
    lines.sort(key=lambda line: (line["cents_per_tonne"], str(line["measure_code"])))
    cumulative_kg = cumulative_cost = selected_kg = selected_capex = 0
    marginal: int | None = None
    for rank, line in enumerate(lines, start=1):
        cumulative_kg += int(line["abatement_kg"])
        cumulative_cost += int(line["annual_cost_cents"])
        line.update(
            {"rank": rank, "cumulative_kg": cumulative_kg, "cumulative_cost_cents": cumulative_cost}
        )
        if target_kg is not None and selected_kg < target_kg:
            line["selected"] = 1
            selected_kg += int(line["abatement_kg"])
            selected_capex += int(line["capex_cents"])
            marginal = int(line["cents_per_tonne"])
    return {
        "lines": lines,
        "measures_n": len(lines),
        "total_abatement_kg": cumulative_kg,
        "negative_cost_kg": sum(
            int(line["abatement_kg"]) for line in lines if int(line["cents_per_tonne"]) < 0
        ),
        "selected_kg": selected_kg,
        "selected_capex_cents": selected_capex,
        "marginal_cents_per_tonne": marginal,
        "target_reached": bool(target_kg is not None and selected_kg >= target_kg),
    }


def interaction_adjusted(measures: list[Row], overlap_bps: int) -> list[Row]:
    """Discount abatement for measures that cannibalise each other.

    Heat recovery and insulation both claim the same therms. Within
    a category, each subsequent measure (by code) keeps only
    ``1 - overlap`` of its claimed abatement; first claims stand.
    """
    arithmetic.require_bps(overlap_bps, "overlap (bps)")
    seen: set[str] = set()
    adjusted: list[Row] = []
    for measure in sorted(measures, key=lambda row: str(row["code"])):
        copy = dict(measure)
        category = str(measure["category"])
        if category in seen:
            copy["abatement_kg_per_year"] = ec.bps_of(
                int(measure["abatement_kg_per_year"]), 10000 - overlap_bps
            )
        seen.add(category)
        adjusted.append(copy)
    return adjusted
