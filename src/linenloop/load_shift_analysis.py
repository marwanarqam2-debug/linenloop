"""Load-shifting analysis: sensitivity, flexibility, carbon, weeks.

Split from :mod:`linenloop.load_shifting` at the analysis seam: the
optimiser and the questions asked of it change separately.
"""

from __future__ import annotations

from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.load_shifting import Job, optimise, validate_jobs


def shift_sensitivity(
    jobs: list[Job],
    prices: list[int],
    demand_millicents_per_kw: int,
    slots: tuple[int, ...] = (60, 30, 15),
) -> list[dict[str, Any]]:
    """Savings at several slot granularities: finer slots, more freedom.

    Jobs whose duration/baseline do not align to a slot are reported
    as infeasible for that granularity rather than silently rounded.
    """
    rows: list[dict[str, Any]] = []
    for slot in slots:
        try:
            result = optimise(jobs, prices, demand_millicents_per_kw, slot)
        except ValidationError as exc:
            rows.append({"slot_minutes": slot, "feasible": False, "reason": exc.message})
            continue
        rows.append(
            {
                "slot_minutes": slot,
                "feasible": True,
                "method": result["method"],
                "savings_cents": result["savings_cents"],
                "optimised_cost_cents": result["optimised_cost_cents"],
            }
        )
    return rows


def flexibility(jobs: list[Job]) -> dict[str, Any]:
    """How much of the load can actually move: slack per job in minutes."""
    validate_jobs(jobs, 1)
    slack = [job.latest_finish - job.duration - job.earliest for job in jobs]
    total_energy = sum(ec.power_energy_milli_kwh(j.power_milli_kw, j.duration) for j in jobs)
    movable = sum(
        ec.power_energy_milli_kwh(j.power_milli_kw, j.duration)
        for j, s in zip(jobs, slack, strict=True)
        if s > 0
    )
    return {
        "jobs": len(jobs),
        "total_slack_minutes": sum(slack),
        "min_slack_minutes": min(slack, default=0),
        "movable_energy_milli_kwh": movable,
        "total_energy_milli_kwh": total_energy,
        "movable_bps": movable * 10000 // total_energy if total_energy else 0,
    }


def carbon_adjusted_prices(
    prices: list[int], grams_per_kwh: list[int], carbon_cents_per_tonne: int
) -> list[int]:
    """Band prices plus a carbon price, for carbon-aware shifting.

    Grid carbon intensity varies by hour like price does; adding
    ``grams/kWh x cents/tonne`` (millicents = grams x price / 1000)
    lets the same optimiser trade money against emissions at a
    stated exchange rate instead of pretending they align.
    """
    if len(prices) != len(grams_per_kwh):
        raise ValidationError("prices and carbon intensities must align by minute")
    v.require_int(carbon_cents_per_tonne, "carbon price (cents/tonne)", 0, 10**9)
    return [
        price + arithmetic.round_div(grams * carbon_cents_per_tonne, 1000)
        for price, grams in zip(prices, grams_per_kwh, strict=True)
    ]


def plan_week(
    jobs: list[Job],
    prices_by_weekday: list[list[int]],
    demand_millicents_per_kw: int,
    slot: int = 15,
    capacity_milli_kw: int | None = None,
) -> dict[str, Any]:
    """Optimise the same job set across a week of weekday price shapes."""
    if len(prices_by_weekday) != 7:
        raise ValidationError("a week needs seven weekday price shapes")
    days = []
    for weekday, prices in enumerate(prices_by_weekday):
        result = optimise(jobs, prices, demand_millicents_per_kw, slot, capacity_milli_kw)
        days.append(
            {
                "weekday": ec.WEEKDAY_NAMES[weekday],
                "baseline_cost_cents": result["baseline_cost_cents"],
                "optimised_cost_cents": result["optimised_cost_cents"],
                "savings_cents": result["savings_cents"],
                "starts": result["starts"],
            }
        )
    return {
        "days": days,
        "baseline_cost_cents": sum(int(d["baseline_cost_cents"]) for d in days),
        "optimised_cost_cents": sum(int(d["optimised_cost_cents"]) for d in days),
        "savings_cents": sum(int(d["savings_cents"]) for d in days),
    }
