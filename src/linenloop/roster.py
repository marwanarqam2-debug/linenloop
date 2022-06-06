"""Persisted roster shifts: who works where, and whether they may.

Assignment is the gate where the people subsystems meet: the member must
be active, hold current training for the shift's role, hold licence and
medical if driving, not be on approved leave, and satisfy the pure
working-time rules against their surrounding shifts. Every refusal names
all of its reasons at once, so a roster clerk fixes the plan in one pass
instead of discovering conflicts one save at a time.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.leave import leave_on
from linenloop.plants import get_plant
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.rostering import RosterRules, ShiftInterval, check_candidate, overtime_minutes
from linenloop.staff import STAFF_ROLES, credential_problems, get_staff
from linenloop.training import training_problems

SHIFT_STATUSES = ("planned", "confirmed", "completed", "cancelled", "no_show")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled", "no_show"),
    "completed": (),
    "cancelled": (),
    "no_show": (),
}
_SELECT = (
    "SELECT r.*, s.code AS staff_code, s.name AS staff_name, p.code AS plant_code,"
    " rt.code AS route_code, veh.code AS vehicle_code FROM roster_shifts r"
    " JOIN staff s ON s.id = r.staff_id LEFT JOIN plants p ON p.id = r.plant_id"
    " LEFT JOIN routes rt ON rt.id = r.route_id"
    " LEFT JOIN vehicles veh ON veh.id = r.vehicle_id"
)


def _interval(row: Row) -> ShiftInterval:
    return ShiftInterval(
        str(row["code"]),
        datetime.fromisoformat(str(row["starts_at"])),
        datetime.fromisoformat(str(row["ends_at"])),
        int(row["break_minutes"]),
    )


def _surrounding(db: Database, staff_id: int, candidate: ShiftInterval) -> list[ShiftInterval]:
    rows = db.query(
        "SELECT * FROM roster_shifts WHERE staff_id = ?"
        " AND status IN ('planned', 'confirmed', 'completed')"
        " AND starts_at >= ? AND starts_at <= ? ORDER BY starts_at",
        (
            staff_id,
            (candidate.starts_at - timedelta(days=14)).isoformat(),
            (candidate.ends_at + timedelta(days=14)).isoformat(),
        ),
    )
    return [_interval(row) for row in rows]


def assignment_problems(
    db: Database,
    member: Row,
    role: str,
    candidate: ShiftInterval,
    rules: RosterRules | None = None,
) -> list[str]:
    """Every reason this member may not take this shift; empty = may."""
    problems: list[str] = []
    day = candidate.starts_at.date()
    if member["status"] != "active":
        problems.append(f"staff member is {member['status']}")
    problems.extend(training_problems(db, member, role, day))
    if role == "driver":
        problems.extend(credential_problems(member, day))
    absence = leave_on(db, int(member["id"]), day)
    if absence is not None:
        problems.append(
            f"on approved {absence['kind']} leave {absence['starts_on']} to {absence['ends_on']}"
        )
    existing = _surrounding(db, int(member["id"]), candidate)
    problems.extend(
        violation.detail
        for violation in check_candidate(existing, candidate, rules or RosterRules())
    )
    return problems


@mutation
def assign_shift(
    db: Database,
    actor: str,
    code: str,
    staff_code: str,
    role: str,
    starts_at: str,
    ends_at: str,
    break_minutes: int = 30,
    plant_code: str | None = None,
    route_code: str | None = None,
    vehicle_code: str | None = None,
    notes: str = "",
) -> Row:
    code = v.require_code(code, "shift code")
    role = v.require_choice(role, STAFF_ROLES, "role")
    candidate = ShiftInterval(
        code,
        v.parse_moment(starts_at, "shift start"),
        v.parse_moment(ends_at, "shift end"),
        v.require_int(break_minutes, "break minutes", 0, 720),
    )
    member = get_staff(db, staff_code)
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else member["plant_id"]
    route_id = vehicle_id = None
    if route_code:
        route = fetch_by_code(db, "SELECT * FROM routes WHERE code = ?", route_code, "route")
        route_id = int(route["id"])
        if role != "driver":
            raise StateError("a route shift needs the driver role")
    if vehicle_code:
        vehicle = fetch_by_code(
            db, "SELECT * FROM vehicles WHERE code = ?", vehicle_code, "vehicle", "vehicle code"
        )
        if vehicle["status"] != "active":
            raise StateError(f"vehicle {vehicle_code} is {vehicle['status']}")
        vehicle_id = int(vehicle["id"])
    problems = assignment_problems(db, member, role, candidate)
    if problems:
        raise ConflictError(f"cannot roster {staff_code} for {code}: " + "; ".join(problems))
    ensure_new_code(db, "roster_shifts", code, "shift")
    cursor = db.execute(
        "INSERT INTO roster_shifts (code, staff_id, plant_id, role, starts_at, ends_at,"
        " break_minutes, route_id, vehicle_id, notes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            member["id"],
            plant_id,
            role,
            candidate.starts_at.isoformat(timespec="minutes"),
            candidate.ends_at.isoformat(timespec="minutes"),
            break_minutes,
            route_id,
            vehicle_id,
            v.optional_text(notes, "notes"),
            utc_now(),
        ),
    )
    shift_id = int(cursor.lastrowid or 0)
    db.audit(actor, "roster.assign", "roster_shift", shift_id, {"code": code, "staff": staff_code})
    return get_shift(db, code)


def get_shift(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{_SELECT} WHERE r.code = ?", code, "shift", "shift code")
    return {**row, "paid_minutes": _interval(row).paid_minutes}


def list_shifts(
    db: Database,
    staff_code: str | None = None,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, SHIFT_STATUSES, "status")
    rows = db.query(
        f"{_SELECT} WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR p.code = ?)"
        " AND (? IS NULL OR r.status = ?) ORDER BY r.starts_at, s.code LIMIT ?",
        (staff_code, staff_code, plant_code, plant_code, status, status, limit),
    )
    return [{**row, "paid_minutes": _interval(row).paid_minutes} for row in rows]


@mutation
def set_shift_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, SHIFT_STATUSES, "status")
    shift = get_shift(db, code)
    check_transition(str(shift["status"]), status, _TRANSITIONS, "shift", code)
    db.execute("UPDATE roster_shifts SET status = ? WHERE id = ?", (status, shift["id"]))
    db.audit(actor, "roster.status", "roster_shift", int(shift["id"]), {"to": status})
    return get_shift(db, code)


def hours_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Paid, contracted and overtime minutes (and overtime cost) per member.

    Contract minutes are pro-rated by whole weeks in the period; a part
    week at either end is charged at the same weekly rate divided by
    seven per day, rounded down, so the contract figure never inflates.
    """
    start = v.parse_date(period_start, "period start")
    end = v.parse_date(period_end, "period end")
    if end < start:
        raise ConflictError("period end must not be before its start")
    days = (end - start).days + 1
    rows = db.query(
        "SELECT s.code AS staff_code, s.name, s.role, s.weekly_contract_minutes,"
        " s.hourly_rate_cents, r.starts_at, r.ends_at, r.break_minutes"
        " FROM roster_shifts r JOIN staff s ON s.id = r.staff_id"
        " WHERE r.status IN ('confirmed', 'completed')"
        " AND substr(r.starts_at, 1, 10) BETWEEN ? AND ? ORDER BY s.code, r.starts_at",
        (start.isoformat(), end.isoformat()),
    )
    totals: dict[str, Row] = {}
    for row in rows:
        bucket = totals.setdefault(
            str(row["staff_code"]),
            {
                "staff_code": row["staff_code"],
                "name": row["name"],
                "role": row["role"],
                "shifts": 0,
                "paid_minutes": 0,
                "contract_minutes": int(row["weekly_contract_minutes"]) * days // 7,
                "hourly_rate_cents": int(row["hourly_rate_cents"]),
            },
        )
        interval = ShiftInterval(
            "",
            datetime.fromisoformat(str(row["starts_at"])),
            datetime.fromisoformat(str(row["ends_at"])),
            int(row["break_minutes"]),
        )
        bucket["shifts"] = int(bucket["shifts"]) + 1
        bucket["paid_minutes"] = int(bucket["paid_minutes"]) + interval.paid_minutes
    result: list[Row] = []
    for bucket in totals.values():
        overtime = overtime_minutes(int(bucket["paid_minutes"]), int(bucket["contract_minutes"]))
        # Overtime at time-and-a-half, rounded half-up to the cent.
        overtime_cost = (overtime * int(bucket["hourly_rate_cents"]) * 3 + 60) // 120
        result.append(
            {**bucket, "overtime_minutes": overtime, "overtime_cost_cents": overtime_cost}
        )
    return result


def coverage(db: Database, day: str, plant_code: str | None = None) -> list[Row]:
    """Rostered headcount and paid minutes by role for one day."""
    on = v.parse_date(day, "day")
    rows = db.query(
        "SELECT r.role, p.code AS plant_code, r.starts_at, r.ends_at, r.break_minutes"
        " FROM roster_shifts r LEFT JOIN plants p ON p.id = r.plant_id"
        " WHERE substr(r.starts_at, 1, 10) = ? AND r.status IN ('planned', 'confirmed')"
        " AND (? IS NULL OR p.code = ?)",
        (on.isoformat(), plant_code, plant_code),
    )
    buckets: dict[tuple[str, str], Row] = {}
    for row in rows:
        key = (str(row["plant_code"] or "-"), str(row["role"]))
        bucket = buckets.setdefault(
            key, {"plant_code": key[0], "role": key[1], "people": 0, "paid_minutes": 0}
        )
        bucket["people"] = int(bucket["people"]) + 1
        bucket["paid_minutes"] = (
            int(bucket["paid_minutes"])
            + ShiftInterval(
                "",
                datetime.fromisoformat(str(row["starts_at"])),
                datetime.fromisoformat(str(row["ends_at"])),
                int(row["break_minutes"]),
            ).paid_minutes
        )
    return [buckets[key] for key in sorted(buckets)]
