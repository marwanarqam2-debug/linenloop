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
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.staff import get_staff
from linenloop.workforce_common import (
    ABSENCE_KINDS,
    bps_of,
    bradford_band,
    bradford_factor,
    contract_minutes,
    labour_cents,
    overlap_days,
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
_SELECT = (
    "SELECT a.*, s.code AS staff_code, s.name AS staff_name, s.role, p.code AS plant_code,"
    " c.code AS cover_staff_code FROM absence_cases a JOIN staff s ON s.id = a.staff_id"
    " LEFT JOIN plants p ON p.id = s.plant_id LEFT JOIN staff c ON c.id = a.cover_staff_id"
)
# Cover is normally bought at time-and-a-half; cost reports state it.
COVER_PREMIUM_BPS = 5000


def _case_costs(db: Database, case: Row) -> Row:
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
    ensure_new_code(db, "absence_cases", code, "absence case")
    cursor = db.execute(
        "INSERT INTO absence_cases (code, staff_id, leave_id, kind, starts_on, ends_on,"
        " scheduled_minutes, reason, reported_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            member["id"],
            leave_id,
            kind,
            start.isoformat(),
            end.isoformat(),
            scheduled_minutes,
            v.optional_text(reason, "reason"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "workforce.absence_report",
        "absence_case",
        int(cursor.lastrowid or 0),
        {"code": code, "staff": staff_code, "kind": kind},
    )
    return get_absence(db, code)


def get_absence(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{_SELECT} WHERE a.code = ?", code, "absence case", "absence code")
    start = date.fromisoformat(str(row["starts_on"]))
    days = (date.fromisoformat(str(row["ends_on"])) - start).days + 1
    return {**row, "calendar_days": days, **_case_costs(db, row)}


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
        f"{_SELECT} WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR a.status = ?)"
        " AND (? IS NULL OR a.kind = ?) ORDER BY a.starts_on, s.code LIMIT ?",
        (staff_code, staff_code, status, status, kind, kind, limit),
    )
    return [{**row, **_case_costs(db, row)} for row in rows]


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


def _period_cases(db: Database, start: date, end: date) -> list[Row]:
    return db.query(
        f"{_SELECT} WHERE a.status != 'cancelled' AND a.starts_on <= ? AND a.ends_on >= ?"
        " ORDER BY s.code, a.starts_on",
        (end.isoformat(), start.isoformat()),
    )


def bradford_report(
    db: Database, period_start: str, period_end: str, min_factor: int = 0
) -> list[Row]:
    """Bradford factor per person over a period, highest first.

    Spells count cases overlapping the period; days are calendar
    days clipped to the period, so a spell straddling the boundary
    contributes only its in-period days. People with no absence are
    omitted -- a factor of zero needs no conversation.
    """
    start, end = v.parse_period(period_start, period_end)
    v.require_int(min_factor, "minimum factor", 0, 100000000)
    buckets: dict[str, Row] = {}
    for case in _period_cases(db, start, end):
        bucket = buckets.setdefault(
            str(case["staff_code"]),
            {
                "staff_code": case["staff_code"],
                "name": case["staff_name"],
                "role": case["role"],
                "plant_code": case["plant_code"] or "-",
                "spells": 0,
                "days": 0,
            },
        )
        bucket["spells"] = int(bucket["spells"]) + 1
        bucket["days"] = int(bucket["days"]) + overlap_days(
            date.fromisoformat(str(case["starts_on"])),
            date.fromisoformat(str(case["ends_on"])),
            start,
            end,
        )
    rows = []
    for bucket in buckets.values():
        factor = bradford_factor(int(bucket["spells"]), int(bucket["days"]))
        rows.append({**bucket, "bradford_factor": factor, "band": bradford_band(factor)})
    rows = [row for row in rows if int(row["bradford_factor"]) >= min_factor]
    return sorted(rows, key=lambda r: (-int(r["bradford_factor"]), str(r["staff_code"])))


def absence_patterns(db: Database, period_start: str, period_end: str) -> Row:
    """When absence starts: by weekday, kind and month, with shares.

    Monday/Friday concentration is the classic pattern worth seeing;
    its share of spells is reported in basis points beside the raw
    counts so a small plant is not misread from percentages alone.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    weekdays = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    by_weekday = {day: 0 for day in weekdays}
    by_kind: dict[str, int] = {}
    by_month: dict[str, int] = {}
    for case in cases:
        starts = date.fromisoformat(str(case["starts_on"]))
        by_weekday[weekdays[starts.weekday()]] += 1
        by_kind[str(case["kind"])] = by_kind.get(str(case["kind"]), 0) + 1
        month = str(case["starts_on"])[:7]
        by_month[month] = by_month.get(month, 0) + 1
    edge = by_weekday["mon"] + by_weekday["fri"]
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "by_weekday": by_weekday,
        "by_kind": dict(sorted(by_kind.items())),
        "by_month": dict(sorted(by_month.items())),
        "monday_friday_cases": edge,
        "monday_friday_bps": bps_of(edge, len(cases)),
    }


def absence_costs(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Cost of absence per plant and role over a period."""
    start, end = v.parse_period(period_start, period_end)
    buckets: dict[tuple[str, str], Row] = {}
    for case in _period_cases(db, start, end):
        key = (str(case["plant_code"] or "-"), str(case["role"]))
        bucket = buckets.setdefault(
            key,
            {
                "plant_code": key[0],
                "role": key[1],
                "cases": 0,
                "scheduled_minutes": 0,
                "cover_minutes": 0,
                "uncovered_minutes": 0,
                "wage_cost_cents": 0,
                "cover_cost_cents": 0,
                "total_cost_cents": 0,
            },
        )
        costs = _case_costs(db, case)
        bucket["cases"] = int(bucket["cases"]) + 1
        for field in ("scheduled_minutes", "cover_minutes"):
            bucket[field] = int(bucket[field]) + int(case[field])
        cost_fields = (
            "uncovered_minutes",
            "wage_cost_cents",
            "cover_cost_cents",
            "total_cost_cents",
        )
        for field in cost_fields:
            bucket[field] = int(bucket[field]) + int(costs[field])
    return [buckets[key] for key in sorted(buckets)]


def cover_success(db: Database, period_start: str, period_end: str) -> Row:
    """How often absence got covered, by case and by minute.

    Resolved cases are covered, uncovered or closed; a still-reported
    case is pending, not a failure. Closed cases count as covered
    only when cover minutes were recorded, so closing an uncovered
    case cannot launder the rate.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    resolved = [c for c in cases if c["status"] in ("covered", "uncovered", "closed")]
    covered = [c for c in resolved if int(c["cover_minutes"]) > 0]
    scheduled = sum(int(c["scheduled_minutes"]) for c in resolved)
    covered_minutes = sum(int(c["cover_minutes"]) for c in resolved)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "pending": len(cases) - len(resolved),
        "resolved": len(resolved),
        "covered_cases": len(covered),
        "uncovered_cases": len(resolved) - len(covered),
        "case_success_bps": bps_of(len(covered), len(resolved)),
        "scheduled_minutes": scheduled,
        "cover_minutes": covered_minutes,
        "minute_success_bps": bps_of(covered_minutes, scheduled),
    }


def absence_overview(db: Database, period_start: str, period_end: str) -> Row:
    """One-screen absence picture for a period."""
    costs = absence_costs(db, period_start, period_end)
    bradford = bradford_report(db, period_start, period_end)
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": sum(int(row["cases"]) for row in costs),
        "total_cost_cents": sum(int(row["total_cost_cents"]) for row in costs),
        "uncovered_minutes": sum(int(row["uncovered_minutes"]) for row in costs),
        "high_bradford": sum(1 for row in bradford if row["band"] in ("high", "very_high")),
        **{
            key: value
            for key, value in cover_success(db, period_start, period_end).items()
            if key.endswith("_bps")
        },
    }


def absence_rate(db: Database, period_start: str, period_end: str) -> Row:
    """Scheduled minutes lost against contracted minutes, in bps.

    The denominator is active staff contract minutes pro-rated over
    the period, so the rate is comparable across plants and months
    of different lengths. Cases are counted whole, not clipped:
    scheduled minutes belong to the case that lost them.
    """
    start, end = v.parse_period(period_start, period_end)
    cases = _period_cases(db, start, end)
    lost = sum(int(case["scheduled_minutes"]) for case in cases)
    staff = db.query("SELECT weekly_contract_minutes FROM staff WHERE status = 'active'")
    contracted = sum(
        contract_minutes(int(row["weekly_contract_minutes"]), start, end) for row in staff
    )
    return {
        "period_start": period_start,
        "period_end": period_end,
        "cases": len(cases),
        "lost_minutes": lost,
        "contracted_minutes": contracted,
        "absence_rate_bps": bps_of(lost, contracted),
    }


def trigger_reviews(db: Database, period_start: str, period_end: str) -> list[Row]:
    """People crossing a review trigger: high Bradford or 4+ spells.

    Either trigger alone earns a return-to-work conversation; the
    row names which fired so the conversation starts from facts.
    """
    rows: list[Row] = []
    for row in bradford_report(db, period_start, period_end):
        triggers = []
        if row["band"] in ("high", "very_high"):
            triggers.append(f"bradford {row['bradford_factor']} ({row['band']})")
        if int(row["spells"]) >= 4:
            triggers.append(f"{row['spells']} spells")
        if triggers:
            rows.append({**row, "triggers": "; ".join(triggers)})
    return rows
