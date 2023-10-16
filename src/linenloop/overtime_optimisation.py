"""Overtime optimisation: cheapest compliant cover for extra demand.

A plan states how many paid minutes a role (optionally at a plant,
optionally skill-gated) needs in a period. Optimising measures what
the roster already supplies, then buys the shortfall from eligible
people cheapest-first across their straight-time and premium tiers
(see :func:`linenloop.workforce_common.allocate_cheapest_cover`).
Eligibility is conservative for a period-level plan: active, right
role and plant, training current at the period start, skill held,
no approved leave overlapping the period, and never beyond a
48-hour-week ceiling pro-rated over the period or the plan's own
per-person overtime cap. What cannot be covered is unfilled, named.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.rostering import ShiftInterval
from linenloop.skills_matrix import get_skill, skill_problems
from linenloop.staff import STAFF_ROLES
from linenloop.training import training_problems
from linenloop.workforce_common import (
    CoverCandidate,
    allocate_cheapest_cover,
    bps_of,
    contract_minutes,
    cover_cost_cents,
    require_level,
    require_premium_bps,
)

PLAN_STATUSES = ("draft", "optimised", "approved", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("optimised", "cancelled"),
    "optimised": ("approved", "cancelled", "draft"),
    "approved": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT o.*, p.code AS plant_code, k.code AS skill_code FROM overtime_plans o"
    " LEFT JOIN plants p ON p.id = o.plant_id LEFT JOIN workforce_skills k ON k.id = o.skill_id"
)
# The rostering weekly cap, pro-rated: a plan may not buy hours the
# assignment gate would refuse shift by shift.
WEEKLY_CAP_MINUTES = 48 * 60


@mutation
def create_plan(
    db: Database,
    actor: str,
    code: str,
    role: str,
    period_start: str,
    period_end: str,
    demand_minutes: int,
    plant_code: str | None = None,
    skill_code: str | None = None,
    min_level: int = 1,
    premium_bps: int = 5000,
    max_overtime_minutes: int = 0,
) -> Row:
    code = v.require_code(code, "overtime plan code")
    role = v.require_choice(role, STAFF_ROLES, "role")
    start, end = v.parse_period(period_start, period_end)
    skill_id = None
    if skill_code:
        skill = get_skill(db, skill_code)
        if skill["status"] != "active":
            raise StateError(f"skill {skill_code} is retired; it cannot gate a plan")
        skill_id = int(skill["id"])
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    ensure_new_code(db, "overtime_plans", code, "overtime plan")
    cursor = db.execute(
        "INSERT INTO overtime_plans (code, plant_id, role, skill_id, min_level, period_start,"
        " period_end, demand_minutes, premium_bps, max_overtime_minutes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant_id,
            role,
            skill_id,
            require_level(min_level, "minimum level"),
            start.isoformat(),
            end.isoformat(),
            v.require_int(demand_minutes, "demand minutes", 1, 10000000),
            require_premium_bps(premium_bps),
            v.require_int(max_overtime_minutes, "maximum overtime minutes", 0, 100000),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "workforce.overtime_plan_create",
        "overtime_plan",
        int(cursor.lastrowid or 0),
        {"code": code, "role": role},
    )
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE o.code = ?", code, "overtime plan", "plan code")


def list_plans(
    db: Database, status: str | None = None, role: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, PLAN_STATUSES)
    if role is not None:
        role = v.require_choice(role, STAFF_ROLES, "role")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR o.status = ?) AND (? IS NULL OR o.role = ?)"
        " ORDER BY o.period_start, o.code LIMIT ?",
        (status, status, role, role, limit),
    )


def _rostered_minutes(db: Database, plan: Row) -> dict[int, int]:
    """Paid roster minutes per staff id in the plan's scope/period."""
    rows = db.query(
        "SELECT r.staff_id, r.starts_at, r.ends_at, r.break_minutes FROM roster_shifts r"
        " WHERE r.role = ? AND r.status IN ('planned', 'confirmed', 'completed')"
        " AND substr(r.starts_at, 1, 10) BETWEEN ? AND ?"
        " AND (? IS NULL OR r.plant_id = ?)",
        (
            plan["role"],
            plan["period_start"],
            plan["period_end"],
            plan["plant_id"],
            plan["plant_id"],
        ),
    )
    totals: dict[int, int] = {}
    for row in rows:
        interval = ShiftInterval(
            "",
            datetime.fromisoformat(str(row["starts_at"])),
            datetime.fromisoformat(str(row["ends_at"])),
            int(row["break_minutes"]),
        )
        totals[int(row["staff_id"])] = totals.get(int(row["staff_id"]), 0) + interval.paid_minutes
    return totals


def demand_gap(db: Database, code: str) -> Row:
    """Demand versus roster for a plan, without optimising anything."""
    plan = get_plan(db, code)
    rostered = sum(_rostered_minutes(db, plan).values())
    demand = int(plan["demand_minutes"])
    return {
        "plan_code": code,
        "role": plan["role"],
        "plant_code": plan["plant_code"] or "-",
        "period_start": plan["period_start"],
        "period_end": plan["period_end"],
        "demand_minutes": demand,
        "rostered_minutes": rostered,
        "shortfall_minutes": max(0, demand - rostered),
        "surplus_minutes": max(0, rostered - demand),
        "coverage_bps": bps_of(min(rostered, demand), demand),
    }


def _candidates(
    db: Database, plan: Row, rostered: dict[int, int]
) -> tuple[list[CoverCandidate], list[Row]]:
    """Eligible cover candidates and the named reasons others are out."""
    start, end = v.parse_period(str(plan["period_start"]), str(plan["period_end"]))
    days = (end - start).days + 1
    ceiling = WEEKLY_CAP_MINUTES * days // 7
    people = db.query(
        "SELECT s.*, p.code AS plant_code FROM staff s LEFT JOIN plants p ON p.id = s.plant_id"
        " WHERE s.role = ? AND (? IS NULL OR s.plant_id = ?) ORDER BY s.code",
        (plan["role"], plan["plant_id"], plan["plant_id"]),
    )
    candidates: list[CoverCandidate] = []
    excluded: list[Row] = []
    for person in people:
        problems: list[str] = []
        if person["status"] != "active":
            problems.append(f"staff member is {person['status']}")
        problems.extend(training_problems(db, person, str(plan["role"]), start))
        problems.extend(
            skill_problems(
                db,
                person,
                plan["skill_id"],
                int(plan["min_level"]),
                start,
                str(plan["skill_code"] or ""),
            )
        )
        # Any approved leave inside the period excludes: a period plan
        # cannot promise which days the extra minutes fall on.
        leave = db.query_one(
            "SELECT kind, starts_on, ends_on FROM staff_leave WHERE staff_id = ?"
            " AND status = 'approved' AND starts_on <= ? AND ends_on >= ?"
            " ORDER BY starts_on LIMIT 1",
            (person["id"], plan["period_end"], plan["period_start"]),
        )
        if leave is not None:
            problems.append(
                f"on approved {leave['kind']} leave {leave['starts_on']} to {leave['ends_on']}"
            )
        already = rostered.get(int(person["id"]), 0)
        contract = contract_minutes(int(person["weekly_contract_minutes"]), start, end)
        straight = max(0, min(contract, ceiling) - already)
        capacity = max(0, ceiling - already - straight)
        cap = int(plan["max_overtime_minutes"])
        if cap:
            capacity = min(capacity, cap)
        if not problems and straight + capacity <= 0:
            problems.append("already at the hours ceiling for the period")
        if problems:
            reason = "; ".join(dict.fromkeys(problems))
            excluded.append({"staff_code": person["code"], "reason": reason})
        else:
            candidates.append(
                CoverCandidate(
                    str(person["code"]), int(person["hourly_rate_cents"]), straight, capacity
                )
            )
    return candidates, excluded


@mutation
def optimise_plan(db: Database, actor: str, code: str) -> Row:
    """Buy the shortfall cheapest-first and persist the allocations.

    Re-optimising an optimised plan replaces its allocations, because
    the roster may have moved since; an approved plan is frozen.
    """
    plan = get_plan(db, code)
    if plan["status"] not in ("draft", "optimised"):
        raise StateError(f"overtime plan {code} is {plan['status']}; it cannot be optimised")
    gap = demand_gap(db, code)
    rostered = _rostered_minutes(db, plan)
    candidates, excluded = _candidates(db, plan, rostered)
    allocated, unfilled = allocate_cheapest_cover(
        candidates, int(gap["shortfall_minutes"]), int(plan["premium_bps"])
    )
    rates = {candidate.staff_code: candidate.hourly_rate_cents for candidate in candidates}
    db.execute("DELETE FROM overtime_allocations WHERE plan_id = ?", (plan["id"],))
    total_cost = premium_cost = 0
    # Rank by minutes bought, then code: the order a manager reads.
    ordered = sorted(allocated.items(), key=lambda item: (-item[1][0], item[0]))
    for rank, (staff_code, (minutes, overtime)) in enumerate(ordered, start=1):
        base, premium, total = cover_cost_cents(
            minutes, overtime, rates[staff_code], int(plan["premium_bps"])
        )
        total_cost += total
        premium_cost += premium
        member = db.query_one("SELECT id FROM staff WHERE code = ?", (staff_code,))
        db.execute(
            "INSERT INTO overtime_allocations (plan_id, staff_id, minutes, overtime_minutes,"
            " hourly_rate_cents, base_cents, premium_cents, total_cents, rank_position, reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan["id"],
                int(member["id"]) if member else 0,
                minutes,
                overtime,
                rates[staff_code],
                base,
                premium,
                total,
                rank,
                f"cheapest compliant cover at {rates[staff_code]} cents/hour",
            ),
        )
    db.execute(
        "UPDATE overtime_plans SET status = 'optimised', rostered_minutes = ?,"
        " shortfall_minutes = ?, unfilled_minutes = ?, total_cost_cents = ?,"
        " premium_cost_cents = ? WHERE id = ?",
        (
            gap["rostered_minutes"],
            gap["shortfall_minutes"],
            unfilled,
            total_cost,
            premium_cost,
            plan["id"],
        ),
    )
    db.audit(
        actor,
        "workforce.overtime_optimise",
        "overtime_plan",
        int(plan["id"]),
        {"code": code, "unfilled": unfilled, "total_cost_cents": total_cost},
    )
    return {**get_plan(db, code), "allocations": list_allocations(db, code), "excluded": excluded}


def list_allocations(db: Database, code: str) -> list[Row]:
    plan = get_plan(db, code)
    return db.query(
        "SELECT a.*, s.code AS staff_code, s.name AS staff_name FROM overtime_allocations a"
        " JOIN staff s ON s.id = a.staff_id WHERE a.plan_id = ?"
        " ORDER BY a.rank_position, s.code",
        (plan["id"],),
    )


@mutation
def set_plan_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Approve an optimised plan, cancel one, or reopen to draft."""
    status = v.require_choice(status, PLAN_STATUSES, "status")
    if status == "optimised":
        raise ValidationError("optimising is the optimise command, not a status move")
    plan = get_plan(db, code)
    check_transition(str(plan["status"]), status, _TRANSITIONS, "overtime plan", code)
    if status == "draft":  # reopening discards the stale allocation
        db.execute("DELETE FROM overtime_allocations WHERE plan_id = ?", (plan["id"],))
        db.execute(
            "UPDATE overtime_plans SET unfilled_minutes = 0, total_cost_cents = 0,"
            " premium_cost_cents = 0 WHERE id = ?",
            (plan["id"],),
        )
    db.execute(
        "UPDATE overtime_plans SET status = ?, decided_at = ? WHERE id = ?",
        (status, utc_now(), plan["id"]),
    )
    db.audit(
        actor,
        "workforce.overtime_status",
        "overtime_plan",
        int(plan["id"]),
        {"code": code, "to": status},
    )
    return get_plan(db, code)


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


# Re-exported so callers need not know which module owns the cap rule.
__all__ = [
    "PLAN_STATUSES",
    "WEEKLY_CAP_MINUTES",
    "create_plan",
    "demand_gap",
    "get_plan",
    "list_allocations",
    "list_plans",
    "optimise_plan",
    "overtime_overview",
    "plan_summary",
    "set_plan_status",
]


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
    candidates, _ = _candidates(db, plan, _rostered_minutes(db, plan))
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
