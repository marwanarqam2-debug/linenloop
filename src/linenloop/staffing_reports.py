"""Staffing gap, capacity and season-cost reporting.

The gap report is the operational answer: which days and roles
are short against the roster already booked, which days demand
more crew than the profile allows, and which days the wash weight
exceeds the plant's declared daily capacity. A plant with no
declared capacity reports ``capacity_unknown`` rather than
passing -- an undeclared limit is not an infinite one.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.hospitality_common import bps_of
from linenloop.season_profiles import get_profile
from linenloop.staffing_plans import get_plan


def plan_days(db: Database, code: str) -> list[dict[str, Any]]:
    """One row per plan day: demand streams, crew, cost, capacity."""
    plan = get_plan(db, code)
    capacity = int(plan["daily_capacity_grams"])
    by_day: dict[str, dict[str, Any]] = {}
    for line in plan["lines"]:
        day = by_day.setdefault(
            str(line["plan_date"]),
            {
                "plan_date": line["plan_date"],
                "demand_pieces": int(line["demand_pieces"]),
                "demand_grams": int(line["demand_grams"]),
                "occupancy_pieces": int(line["occupancy_pieces"]),
                "event_pieces": int(line["event_pieces"]),
                "towel_pieces": int(line["towel_pieces"]),
                "base_pieces": int(line["base_pieces"]),
                "planned_staff": 0,
                "required_staff": 0,
                "unmet_staff": 0,
                "rostered_staff": 0,
                "gap_staff": 0,
                "cost_cents": 0,
            },
        )
        for field in (
            "planned_staff",
            "required_staff",
            "unmet_staff",
            "rostered_staff",
            "gap_staff",
            "cost_cents",
        ):
            day[field] = int(day[field]) + int(line[field])
    result = []
    for day in (by_day[key] for key in sorted(by_day)):
        day["capacity_grams"] = capacity if capacity > 0 else None
        day["capacity_unknown"] = capacity == 0
        day["utilisation_bps"] = bps_of(int(day["demand_grams"]), capacity) if capacity else None
        day["over_capacity"] = capacity > 0 and int(day["demand_grams"]) > capacity
        result.append(day)
    return result


def staffing_gaps(db: Database, code: str) -> dict[str, Any]:
    """Short roles, unmet crew and over-capacity days for a plan."""
    plan = get_plan(db, code)
    role_gaps = [
        {
            "plan_date": line["plan_date"],
            "role": line["role"],
            "planned_staff": int(line["planned_staff"]),
            "rostered_staff": int(line["rostered_staff"]),
            "gap_staff": int(line["gap_staff"]),
            "unmet_staff": int(line["unmet_staff"]),
            "required_minutes": int(line["required_minutes"]),
            "rostered_minutes": int(line["rostered_minutes"]),
        }
        for line in plan["lines"]
        if int(line["gap_staff"]) > 0 or int(line["unmet_staff"]) > 0
    ]
    days = plan_days(db, code)
    over = [day for day in days if day["over_capacity"]]
    unknown = [day for day in days if day["capacity_unknown"]]
    return {
        "plan_code": code,
        "status": plan["status"],
        "plant_code": plan["plant_code"],
        "role_gaps": role_gaps,
        "over_capacity_days": [str(day["plan_date"]) for day in over],
        "capacity_unknown_days": [str(day["plan_date"]) for day in unknown],
        "total_gap_staff_days": sum(gap["gap_staff"] for gap in role_gaps),
        "total_unmet_staff_days": sum(gap["unmet_staff"] for gap in role_gaps),
        "has_gaps": bool(role_gaps or over),
    }


def season_summary(db: Database, profile_code: str) -> dict[str, Any]:
    """Cost and crew shape across every plan on a season profile."""
    profile = get_profile(db, profile_code)
    plans = db.query(
        "SELECT spn.code, spn.status, spn.period_start, spn.period_end,"
        " COALESCE(SUM(l.cost_cents), 0) AS cost_cents,"
        " COALESCE(SUM(l.planned_staff), 0) AS staff_days,"
        " COALESCE(MAX(l.demand_pieces), 0) AS peak_demand_pieces"
        " FROM staffing_plans spn"
        " LEFT JOIN staffing_plan_lines l ON l.plan_id = spn.id"
        " WHERE spn.profile_id = ?"
        " GROUP BY spn.code, spn.status, spn.period_start, spn.period_end"
        " ORDER BY spn.period_start, spn.code",
        (profile["id"],),
    )
    live = [row for row in plans if row["status"] in ("approved", "published")]
    return {
        "profile_code": profile_code,
        "kind": profile["kind"],
        "plant_code": profile["plant_code"],
        "starts_on": profile["starts_on"],
        "ends_on": profile["ends_on"],
        "plans": plans,
        "live_cost_cents": sum(int(row["cost_cents"]) for row in live),
        "live_staff_days": sum(int(row["staff_days"]) for row in live),
        "peak_demand_pieces": max((int(row["peak_demand_pieces"]) for row in plans), default=0),
    }
