"""Absence analytics: Bradford factor, patterns, cost, cover success.

An absence case is an operational event -- someone cannot work a
scheduled stretch and the plant must cover it -- distinct from the
leave entitlement record it may link to. Cases carry the scheduled
minutes lost and, once covered, who covered how many minutes, so
cost and cover success are measured rather than estimated after the
fact. Bradford factor (spells squared times days) surfaces frequent
short absence that a day count alone hides; bands prompt a
conversation, they never trigger a sanction by themselves.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leave import leave_on, weekday_count
from linenloop.records import check_transition, create_coded, fetch_by_code
from linenloop.staff import get_staff
from linenloop.workforce_common import (
    ABSENCE_KINDS,
    labour_cents,
    premium_cents,
)

CASE_STATUSES = ("reported", "covered", "uncovered", "closed", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("covered", "uncovered", "cancelled"),
    "covered": ("closed", "cancelled"),
    "uncovered": ("closed", "cancelled"),
    "closed": (),
    "cancelled": (),
}
CASE_SELECT = (
    "SELECT a.*, s.code AS staff_code, s.name AS staff_name, s.role, p.code AS plant_code,"
    " c.code AS cover_staff_code FROM absence_cases a JOIN staff s ON s.id = a.staff_id"
    " LEFT JOIN plants p ON p.id = s.plant_id LEFT JOIN staff c ON c.id = a.cover_staff_id"
)
# Cover is normally bought at time-and-a-half; cost reports state it.
COVER_PREMIUM_BPS = 5000


def case_costs(db: Database, case: Row) -> Row:
    """Wage, cover and total cost of one case in exact cents.

    Wage cost values the scheduled minutes lost at the absent
    person's rate (paid absence or lost output, either way the plant
    carries it); cover cost values covered minutes at the cover
    person's rate plus the premium uplift. Uncovered minutes are the
    scheduled remainder nobody worked.
    """
    absent = get_staff(db, str(case["staff_code"]))
    wage = labour_cents(int(case["scheduled_minutes"]), int(absent["hourly_rate_cents"]))
    cover_cost = 0
    if case["cover_staff_code"]:
        cover = get_staff(db, str(case["cover_staff_code"]))
        minutes, rate = int(case["cover_minutes"]), int(cover["hourly_rate_cents"])
        cover_cost = labour_cents(minutes, rate) + premium_cents(minutes, rate, COVER_PREMIUM_BPS)
    return {
        "wage_cost_cents": wage,
        "cover_cost_cents": cover_cost,
        "total_cost_cents": wage + cover_cost,
        "uncovered_minutes": max(0, int(case["scheduled_minutes"]) - int(case["cover_minutes"])),
    }


@mutation
def report_absence(
    db: Database,
    actor: str,
    code: str,
    staff_code: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    scheduled_minutes: int = 0,
    reason: str = "",
    leave_id: int | None = None,
) -> Row:
    code = v.require_code(code, "absence code")
    member = get_staff(db, staff_code)
    if member["status"] == "left":
        raise StateError(f"{staff_code} has left; absence cannot be reported for them")
    kind = v.require_choice(kind, ABSENCE_KINDS, "absence kind")
    start, end = v.parse_date(starts_on, "absence start"), v.parse_date(ends_on, "absence end")
    weekdays = weekday_count(start, end)  # validates ordering, named
    if scheduled_minutes == 0:
        # Default: a contract day per weekday lost. Explicit minutes
        # win, because part-time patterns are rarely five equal days.
        scheduled_minutes = int(member["weekly_contract_minutes"]) * weekdays // 5
    v.require_int(scheduled_minutes, "scheduled minutes", 1, 100000)
    if leave_id is not None:
        leave = db.query_one("SELECT staff_id FROM staff_leave WHERE id = ?", (leave_id,))
        if leave is None:
            raise ValidationError(f"no such leave record: {leave_id}")
        if int(leave["staff_id"]) != int(member["id"]):
            raise ValidationError("linked leave belongs to a different staff member")
    clash = db.query_one(
        "SELECT code FROM absence_cases WHERE staff_id = ? AND status != 'cancelled'"
        " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on LIMIT 1",
        (member["id"], end.isoformat(), start.isoformat()),
    )
    if clash:
        raise ConflictError(f"{staff_code} already has absence case {clash['code']} overlapping")
    create_coded(
        db,
        actor,
        "absence_cases",
        "absence_case",
        "absence case",
        {
            "code": code,
            "staff_id": member["id"],
            "leave_id": leave_id,
            "kind": kind,
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "scheduled_minutes": scheduled_minutes,
            "reason": v.optional_text(reason, "reason"),
            "reported_by": actor,
            "created_at": utc_now(),
        },
        {"code": code, "staff": staff_code, "kind": kind},
        action="workforce.absence_report",
    )
    return get_absence(db, code)


def get_absence(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{CASE_SELECT} WHERE a.code = ?", code, "absence case", "absence code")
    start = date.fromisoformat(str(row["starts_on"]))
    days = (date.fromisoformat(str(row["ends_on"])) - start).days + 1
    return {**row, "calendar_days": days, **case_costs(db, row)}


def list_absences(
    db: Database,
    staff_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CASE_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, ABSENCE_KINDS, "absence kind")
    rows = db.query(
        f"{CASE_SELECT} WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR a.status = ?)"
        " AND (? IS NULL OR a.kind = ?) ORDER BY a.starts_on, s.code LIMIT ?",
        (staff_code, staff_code, status, status, kind, kind, limit),
    )
    return [{**row, **case_costs(db, row)} for row in rows]


@mutation
def assign_cover(
    db: Database, actor: str, code: str, cover_staff_code: str, cover_minutes: int | None = None
) -> Row:
    """Record who covered an absence, gating the cover person.

    Cover cannot be the absent person, someone who has left, or
    someone on approved leave during the absence. Minutes default to
    the full scheduled stretch and may not exceed it: partial cover
    is real, over-cover is a data error.
    """
    case, cover = get_absence(db, code), get_staff(db, cover_staff_code)
    if case["status"] not in ("reported", "uncovered"):
        raise StateError(f"absence case {code} is {case['status']}; cover is settled")
    if cover_staff_code == case["staff_code"]:
        raise ValidationError("the absent person cannot cover their own absence")
    if cover["status"] != "active":
        raise StateError(f"{cover_staff_code} is {cover['status']}; they cannot cover")
    start = date.fromisoformat(str(case["starts_on"]))
    end = date.fromisoformat(str(case["ends_on"]))
    cursor = start
    while cursor <= end:
        leave = leave_on(db, int(cover["id"]), cursor)
        if leave is not None:
            raise ConflictError(
                f"{cover_staff_code} is on approved {leave['kind']} leave"
                f" {leave['starts_on']} to {leave['ends_on']}"
            )
        cursor += timedelta(days=1)
    minutes = int(case["scheduled_minutes"]) if cover_minutes is None else cover_minutes
    v.require_int(minutes, "cover minutes", 1, int(case["scheduled_minutes"]))
    db.execute(
        "UPDATE absence_cases SET cover_staff_id = ?, cover_minutes = ?,"
        " status = 'covered' WHERE id = ?",
        (cover["id"], minutes, case["id"]),
    )
    db.audit(
        actor,
        "workforce.absence_cover",
        "absence_case",
        int(case["id"]),
        {"code": code, "cover": cover_staff_code, "minutes": minutes},
    )
    return get_absence(db, code)


@mutation
def set_absence_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Mark uncovered, close, or cancel; covered needs assign-cover."""
    status = v.require_choice(status, CASE_STATUSES, "status")
    if status == "covered":
        raise ValidationError("covering is the assign-cover command, not a status move")
    if status == "reported":
        raise ValidationError("an absence case cannot move back to reported")
    case = get_absence(db, code)
    check_transition(str(case["status"]), status, _TRANSITIONS, "absence case", code)
    db.execute(
        "UPDATE absence_cases SET status = ?,"
        " closed_at = CASE WHEN ? IN ('closed', 'cancelled') THEN ? ELSE closed_at END"
        " WHERE id = ?",
        (status, status, utc_now(), case["id"]),
    )
    db.audit(
        actor,
        "workforce.absence_status",
        "absence_case",
        int(case["id"]),
        {"code": code, "to": status},
    )
    return get_absence(db, code)
