"""Scenario rollup: combine recorded runs into one annual position.

Each optimisation round answers its own question; a budget meeting
asks what they add up to. A scenario names persisted runs -- shift
plans (daily saving annualised over operating days), heat
assessments (already annual), water simulations (freshwater valued
at a stated price), settled demand-response events (net cash) --
and sums them with every component itemised, so the total can be
unpicked back to the run that produced each line. Nothing is
re-modelled here; if a run is stale, the scenario is stale, visibly.
"""

from __future__ import annotations

from typing import Any

from linenloop import arithmetic
from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.demand_response import get_event
from linenloop.errors import ValidationError
from linenloop.heat_recovery import get_recovery_run
from linenloop.load_shifting import get_shift_plan
from linenloop.water_reuse import get_reuse_run


def _codes(text: str, field: str) -> list[str]:
    codes = [part.strip() for part in text.split(",") if part.strip()]
    if len(set(codes)) != len(codes):
        raise ValidationError(f"{field} names a run twice")
    return [v.require_code(code, field) for code in codes]


def scenario(
    db: Database,
    shift_plan_codes: str = "",
    heat_run_codes: str = "",
    water_run_codes: str = "",
    dr_event_codes: str = "",
    operating_days: int = 300,
    water_millicents_per_litre: int = 2,
    sewer_millicents_per_litre: int = 1,
) -> dict[str, Any]:
    """Annualised benefit of a named set of persisted runs."""
    v.require_int(operating_days, "operating days", 1, 366)
    v.require_int(water_millicents_per_litre, "water price (millicents/litre)", 0, 10**6)
    v.require_int(sewer_millicents_per_litre, "sewer price (millicents/litre)", 0, 10**6)
    components: list[dict[str, Any]] = []

    def add(area: str, code: str, annual_cents: int, detail: str) -> None:
        components.append(
            {"area": area, "code": code, "annual_cents": annual_cents, "detail": detail}
        )

    for code in _codes(shift_plan_codes, "shift plans"):
        plan = get_shift_plan(db, code)
        add(
            "load_shift",
            code,
            int(plan["savings_cents"]) * operating_days,
            f"{plan['savings_cents']} cents/day x {operating_days} days",
        )
    for code in _codes(heat_run_codes, "heat runs"):
        run = get_recovery_run(db, code)
        add(
            "heat_recovery",
            code,
            int(run["annual_saving_cents"]),
            f"payback {run['payback_months']} months",
        )
    combined_water_price = water_millicents_per_litre + sewer_millicents_per_litre
    for code in _codes(water_run_codes, "water runs"):
        run = get_reuse_run(db, code)
        annual_litres = arithmetic.round_div(
            int(run["freshwater_saved_litres"]) * operating_days, int(run["days"])
        )
        add(
            "water_reuse",
            code,
            arithmetic.round_div(annual_litres * combined_water_price, 1000),
            f"{annual_litres} litres/year saved",
        )
    for code in _codes(dr_event_codes, "demand response events"):
        event = _settled_event(db, code)
        add(
            "demand_response",
            code,
            int(event["net_cents"]),
            f"performance {event['performance_bps']} bps",
        )
    if not components:
        raise ValidationError("a scenario needs at least one named run")
    total = sum(int(component["annual_cents"]) for component in components)
    by_area: dict[str, int] = {}
    for component in components:
        area = str(component["area"])
        by_area[area] = by_area.get(area, 0) + int(component["annual_cents"])
    return {
        "components": components,
        "by_area_cents": by_area,
        "total_annual_cents": total,
        "operating_days": operating_days,
    }


def _settled_event(db: Database, code: str) -> Row:
    event = get_event(db, code)
    if event["status"] != "settled":
        raise ValidationError(
            f"demand response event {code} is {event['status']},"
            " not settled; unsettled cash is not a benefit"
        )
    return event


def compare_scenarios(db: Database, left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    """Difference between two scenario rollups, by area and total."""
    areas = sorted(set(left["by_area_cents"]) | set(right["by_area_cents"]))
    return {
        "areas": [
            {
                "area": area,
                "left_cents": int(left["by_area_cents"].get(area, 0)),
                "right_cents": int(right["by_area_cents"].get(area, 0)),
                "difference_cents": int(right["by_area_cents"].get(area, 0))
                - int(left["by_area_cents"].get(area, 0)),
            }
            for area in areas
        ],
        "left_total_cents": left["total_annual_cents"],
        "right_total_cents": right["total_annual_cents"],
        "difference_cents": int(right["total_annual_cents"]) - int(left["total_annual_cents"]),
    }
