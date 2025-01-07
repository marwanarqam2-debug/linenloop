"""Overtime plan reporting: summaries, period overview, scenarios.

Split from :mod:`linenloop.overtime_optimisation` at the read seam:
buying cover and reporting on it change for different reasons.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row
from linenloop.overtime_optimisation import (
    candidates_for_plan,
    demand_gap,
    get_plan,
    list_allocations,
    rostered_minutes,
)
from linenloop.workforce_common import (
    allocate_cheapest_cover,
    bps_of,
    cover_cost_cents,
    require_premium_bps,
)


def plan_summary(db: Database, code: str) -> Row:
    """One plan's economics: cover bought, premium share, fairness."""
    plan = get_plan(db, code)
    allocations = list_allocations(db, code)
    minutes = [int(row["minutes"]) for row in allocations]
    return {
        "plan_code": code,
        "status": plan["status"],
        "role": plan["role"],
        "demand_minutes": int(plan["demand_minutes"]),
        "rostered_minutes": int(plan["rostered_minutes"]),
        "shortfall_minutes": int(plan["shortfall_minutes"]),
        "covered_minutes": sum(minutes),
        "unfilled_minutes": int(plan["unfilled_minutes"]),
        "people": len(allocations),
        "overtime_minutes": sum(int(r["overtime_minutes"]) for r in allocations),
        "total_cost_cents": int(plan["total_cost_cents"]),
        "premium_cost_cents": int(plan["premium_cost_cents"]),
        "premium_share_bps": bps_of(int(plan["premium_cost_cents"]), int(plan["total_cost_cents"])),
        "max_allocation_minutes": max(minutes) if minutes else 0,
        "min_allocation_minutes": min(minutes) if minutes else 0,
        "spread_minutes": (max(minutes) - min(minutes)) if minutes else 0,
    }


def overtime_overview(db: Database, period_start: str, period_end: str) -> Row:
    """Plans overlapping a period: demand, unfilled, premium spend."""
    start, end = v.parse_period(period_start, period_end)
    row = db.query_one(
        "SELECT COUNT(*) AS plans, COALESCE(SUM(demand_minutes), 0) AS demand,"
        " COALESCE(SUM(shortfall_minutes), 0) AS shortfall,"
        " COALESCE(SUM(unfilled_minutes), 0) AS unfilled,"
        " COALESCE(SUM(total_cost_cents), 0) AS total_cost,"
        " COALESCE(SUM(premium_cost_cents), 0) AS premium_cost FROM overtime_plans"
        " WHERE status IN ('optimised', 'approved') AND period_start <= ? AND period_end >= ?",
        (end.isoformat(), start.isoformat()),
    )
    row = row or {}
    return {
        "period_start": period_start,
        "period_end": period_end,
        "plans": int(row.get("plans", 0)),
        "demand_minutes": int(row.get("demand", 0)),
        "shortfall_minutes": int(row.get("shortfall", 0)),
        "unfilled_minutes": int(row.get("unfilled", 0)),
        "total_cost_cents": int(row.get("total_cost", 0)),
        "premium_cost_cents": int(row.get("premium_cost", 0)),
    }


def scenario_preview(db: Database, code: str, premium_rates: list[int]) -> list[Row]:
    """What the same shortfall costs at other premium rates.

    A negotiation aid: the allocation is recomputed per rate without
    persisting, because the cheapest cover itself changes when the
    premium crosses a colleague's straight-time rate. The plan's own
    rate is always included so the comparison has its baseline.
    """
    plan = get_plan(db, code)
    rates = sorted({int(plan["premium_bps"]), *premium_rates})
    for rate in rates:
        require_premium_bps(rate)
    gap = demand_gap(db, code)
    candidates, _ = candidates_for_plan(db, plan, rostered_minutes(db, plan))
    rate_by_code = {c.staff_code: c.hourly_rate_cents for c in candidates}
    rows: list[Row] = []
    for rate in rates:
        allocated, unfilled = allocate_cheapest_cover(
            candidates, int(gap["shortfall_minutes"]), rate
        )
        total = premium = 0
        for staff_code, (minutes, overtime) in allocated.items():
            _, premium_part, total_part = cover_cost_cents(
                minutes, overtime, rate_by_code[staff_code], rate
            )
            total += total_part
            premium += premium_part
        rows.append(
            {
                "plan_code": code,
                "premium_bps": rate,
                "covered_minutes": sum(m for m, _ in allocated.values()),
                "unfilled_minutes": unfilled,
                "people": len(allocated),
                "total_cost_cents": total,
                "premium_cost_cents": premium,
                "is_plan_rate": 1 if rate == int(plan["premium_bps"]) else 0,
            }
        )
    return rows
