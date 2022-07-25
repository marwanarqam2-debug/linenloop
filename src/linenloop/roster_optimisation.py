"""Roster optimisation: assign staff to required shifts fairly and cheaply.

Demand is a list of required shifts (role, plant, minutes, required
training). Staff carry roles, home plant, contracted minutes, hourly
cost and current training. Assignment is greedy by scarcity -- shifts
fewest people can cover are filled first -- scoring each candidate on
overtime beyond contract, travel from home plant, and cost, so the
plan spreads hours before it buys overtime. Unfilled shifts name why:
nobody qualified, or everybody qualified already at their cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from linenloop.db import Database, Row
from linenloop.errors import ConflictError


@dataclass(frozen=True)
class StaffMember:
    code: str
    role: str
    plant_code: str
    contracted_minutes: int
    hourly_rate_cents: int
    training: frozenset[str] = frozenset()
    max_minutes: int = 0  # 0 means contracted + 50% overtime ceiling


@dataclass(frozen=True)
class ShiftDemand:
    code: str
    role: str
    plant_code: str
    minutes: int
    required_training: str = ""


@dataclass
class Assignment:
    shift_code: str
    staff_code: str
    minutes: int
    overtime_minutes: int
    cost_cents: int
    travel: bool


@dataclass
class RosterPlan:
    assignments: list[Assignment] = field(default_factory=list)
    unfilled: list[tuple[ShiftDemand, str]] = field(default_factory=list)
    minutes_by_staff: dict[str, int] = field(default_factory=dict)

    @property
    def total_cost_cents(self) -> int:
        return sum(a.cost_cents for a in self.assignments)

    @property
    def overtime_minutes(self) -> int:
        return sum(a.overtime_minutes for a in self.assignments)


def _cap(member: StaffMember) -> int:
    return member.max_minutes or member.contracted_minutes * 3 // 2


def _qualified(member: StaffMember, shift: ShiftDemand) -> bool:
    if member.role != shift.role:
        return False
    return not shift.required_training or shift.required_training in member.training


def _score(
    member: StaffMember, shift: ShiftDemand, minutes_by_staff: dict[str, int]
) -> tuple[int, int, int, str]:
    assigned = minutes_by_staff[member.code]
    overtime = max(0, assigned + shift.minutes - member.contracted_minutes)
    travel = 0 if member.plant_code == shift.plant_code else 1
    return (overtime, travel, member.hourly_rate_cents, member.code)


def plan_roster(shifts: list[ShiftDemand], staff: list[StaffMember]) -> RosterPlan:
    codes = [shift.code for shift in shifts]
    if len(set(codes)) != len(codes):
        raise ConflictError("duplicate shift demand code")
    for shift in shifts:
        if shift.minutes <= 0:
            raise ConflictError(f"shift {shift.code} minutes must be positive")
    plan = RosterPlan(minutes_by_staff={member.code: 0 for member in staff})
    # Scarcest shifts first: fewest qualified staff, then longest.
    ordered = sorted(
        shifts,
        key=lambda shift: (
            sum(1 for member in staff if _qualified(member, shift)),
            -shift.minutes,
            shift.code,
        ),
    )
    for shift in ordered:
        qualified = [member for member in staff if _qualified(member, shift)]
        if not qualified:
            plan.unfilled.append((shift, f"no {shift.role} with required training"))
            continue
        available = [
            member
            for member in qualified
            if plan.minutes_by_staff[member.code] + shift.minutes <= _cap(member)
        ]
        if not available:
            plan.unfilled.append((shift, "every qualified member is at their hours cap"))
            continue

        chosen = min(available, key=lambda m: _score(m, shift, plan.minutes_by_staff))
        assigned_before = plan.minutes_by_staff[chosen.code]
        overtime = max(
            0, assigned_before + shift.minutes - max(chosen.contracted_minutes, assigned_before)
        )
        straight = shift.minutes - overtime
        cost = (
            straight * chosen.hourly_rate_cents + overtime * chosen.hourly_rate_cents * 3 // 2 + 30
        ) // 60
        plan.minutes_by_staff[chosen.code] += shift.minutes
        plan.assignments.append(
            Assignment(
                shift_code=shift.code,
                staff_code=chosen.code,
                minutes=shift.minutes,
                overtime_minutes=overtime,
                cost_cents=cost,
                travel=chosen.plant_code != shift.plant_code,
            )
        )
    return plan


def staff_pool(db: Database) -> list[StaffMember]:
    rows = db.query(
        "SELECT s.code, s.role, COALESCE(p.code, '') AS plant_code,"
        " s.weekly_contract_minutes AS contracted_minutes, s.hourly_rate_cents FROM staff s"
        " LEFT JOIN plants p ON p.id = s.plant_id WHERE s.status = 'active' ORDER BY s.code"
    )
    pool: list[StaffMember] = []
    for row in rows:
        training = db.query(
            "SELECT DISTINCT c.code FROM training_records r"
            " JOIN training_courses c ON c.id = r.course_id"
            " JOIN staff s ON s.id = r.staff_id WHERE s.code = ?"
            " AND (r.expires_on IS NULL OR r.expires_on >= date('now'))",
            (row["code"],),
        )
        pool.append(
            StaffMember(
                code=str(row["code"]),
                role=str(row["role"]),
                plant_code=str(row["plant_code"]),
                contracted_minutes=int(row["contracted_minutes"]),
                hourly_rate_cents=int(row["hourly_rate_cents"]),
                training=frozenset(str(t["code"]) for t in training),
            )
        )
    return pool


def roster_report(db: Database, shifts: list[ShiftDemand]) -> Row:
    plan = plan_roster(shifts, staff_pool(db))
    return {
        "assignments": [
            {
                "shift_code": a.shift_code,
                "staff_code": a.staff_code,
                "minutes": a.minutes,
                "overtime_minutes": a.overtime_minutes,
                "cost_cents": a.cost_cents,
                "travel": a.travel,
            }
            for a in plan.assignments
        ],
        "unfilled": [
            {"shift_code": shift.code, "reason": reason} for shift, reason in plan.unfilled
        ],
        "minutes_by_staff": plan.minutes_by_staff,
        "total_cost_cents": plan.total_cost_cents,
        "overtime_minutes": plan.overtime_minutes,
    }
