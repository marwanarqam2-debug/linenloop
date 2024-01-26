"""The demand-to-staffing derivation itself.

Four named streams -- published occupancy demand, confirmed event
linen, expected towel issues, season-scaled base load -- summed
per day and turned into crew numbers by each role's labour
standard. Required crew is never silently clamped to the profile
maximum: the excess is ``unmet_staff`` on the line.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError
from linenloop.hospitality_common import ceil_div, date_range
from linenloop.money import labour_cents
from linenloop.occupancy_demand import plant_demand_on
from linenloop.season_profiles import get_profile
from linenloop.staffing_plans import MAX_PLAN_DAYS, get_plan


def _event_demand_on(db: Database, plant_id: int, day: str) -> tuple[int, int]:
    row = db.query_one(
        "SELECT COALESCE(SUM(l.quantity), 0) AS pieces,"
        " COALESCE(SUM(l.quantity * i.weight_grams), 0) AS grams"
        " FROM event_order_lines l JOIN event_orders o ON o.id = l.order_id"
        " JOIN items i ON i.id = l.item_id"
        " WHERE o.plant_id = ? AND o.event_date = ?"
        " AND o.status IN ('confirmed', 'setup', 'in_service', 'teardown')",
        (plant_id, day),
    )
    return (int(row["pieces"]), int(row["grams"])) if row else (0, 0)


def _towel_demand(db: Database, plant_id: int) -> tuple[int, int]:
    """Expected daily towel issues and their weight at a plant.

    Weight uses the allocation-weighted mean item weight per
    programme; a programme with no pool items contributes pieces
    but no grams, which the capacity report names as unknown.
    """
    pieces = 0
    grams = 0
    programmes = db.query(
        "SELECT id, expected_daily_issues FROM towel_programmes"
        " WHERE plant_id = ? AND status = 'active' ORDER BY code",
        (plant_id,),
    )
    for programme in programmes:
        expected = int(programme["expected_daily_issues"])
        pieces += expected
        pool = db.query(
            "SELECT pi.allocated_qty, i.weight_grams FROM towel_pool_items pi"
            " JOIN items i ON i.id = pi.item_id WHERE pi.programme_id = ?",
            (programme["id"],),
        )
        allocated = sum(int(row["allocated_qty"]) for row in pool)
        if allocated and expected:
            weighted = sum(int(row["allocated_qty"]) * int(row["weight_grams"]) for row in pool)
            grams += ceil_div(expected * weighted, allocated)
    return pieces, grams


def _rostered(db: Database, plant_id: int, day: str, role: str) -> tuple[int, int]:
    rows = db.query(
        "SELECT staff_id, starts_at, ends_at, break_minutes FROM roster_shifts"
        " WHERE plant_id = ? AND role = ? AND substr(starts_at, 1, 10) = ?"
        " AND status IN ('planned', 'confirmed')",
        (plant_id, role, day),
    )
    minutes = 0
    for row in rows:
        span = datetime.fromisoformat(str(row["ends_at"])) - datetime.fromisoformat(
            str(row["starts_at"])
        )
        minutes += int(span.total_seconds() // 60) - int(row["break_minutes"])
    return len({int(row["staff_id"]) for row in rows}), minutes


@mutation
def derive_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    if plan["status"] != "draft":
        raise StateError(f"plan {code} is {plan['status']}; derivation runs in draft")
    profile = get_profile(db, str(plan["profile_code"]))
    plant_id = int(plan["plant_id"])
    days = date_range(
        v.parse_date(str(plan["period_start"])),
        v.parse_date(str(plan["period_end"])),
        MAX_PLAN_DAYS,
        "plan period",
    )
    towel_pieces, towel_grams = _towel_demand(db, plant_id)
    multiplier = int(profile["demand_multiplier_bps"])
    base_pieces = ceil_div(int(plan["base_pieces_per_day"]) * multiplier, 10000)
    base_grams = ceil_div(int(plan["base_grams_per_day"]) * multiplier, 10000)
    db.execute("DELETE FROM staffing_plan_lines WHERE plan_id = ?", (plan["id"],))
    for day in days:
        occupancy_pieces, occupancy_grams = plant_demand_on(db, plant_id, day.isoformat())
        event_pieces, event_grams = _event_demand_on(db, plant_id, day.isoformat())
        demand_pieces = occupancy_pieces + event_pieces + towel_pieces + base_pieces
        demand_grams = occupancy_grams + event_grams + towel_grams + base_grams
        for role in profile["roles"]:
            required_minutes = ceil_div(
                demand_pieces * int(role["share_bps"]) * 60, 10000 * int(role["pieces_per_hour"])
            )
            required_staff = ceil_div(required_minutes, int(role["shift_minutes"]))
            planned = min(max(required_staff, int(role["min_staff"])), int(role["max_staff"]))
            rostered_staff, rostered_minutes = _rostered(
                db, plant_id, day.isoformat(), str(role["role"])
            )
            db.execute(
                "INSERT INTO staffing_plan_lines (plan_id, plan_date, role,"
                " demand_pieces, demand_grams, occupancy_pieces, event_pieces,"
                " towel_pieces, base_pieces, required_minutes, required_staff,"
                " planned_staff, unmet_staff, rostered_staff, rostered_minutes,"
                " gap_staff, cost_cents)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    plan["id"],
                    day.isoformat(),
                    role["role"],
                    demand_pieces,
                    demand_grams,
                    occupancy_pieces,
                    event_pieces,
                    towel_pieces,
                    base_pieces,
                    required_minutes,
                    required_staff,
                    planned,
                    max(0, required_staff - int(role["max_staff"])),
                    rostered_staff,
                    rostered_minutes,
                    max(0, planned - rostered_staff),
                    labour_cents(
                        planned * int(role["shift_minutes"]), int(role["hourly_cost_cents"])
                    ),
                ),
            )
    db.audit(
        actor,
        "staffing_plan.derive",
        "staffing_plan",
        int(plan["id"]),
        {"code": code, "days": len(days), "roles": len(profile["roles"])},
    )
    return get_plan(db, code)
