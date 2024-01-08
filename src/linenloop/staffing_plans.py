"""Staffing plans: hospitality demand turned into crew numbers.

For each day in the plan period the derivation sums four named
streams at the plant -- published occupancy demand, confirmed
event linen, expected towel issues, and the season-scaled base
load -- then applies each role's labour standard. Required crew
is never silently clamped to the profile maximum: the excess is
``unmet_staff`` on the line, and the roster already booked for
that day/role sits beside the requirement as ``gap_staff``.
Plans are drafted, derived, approved by a second person, then
published, superseding any overlapping published plan.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.hospitality_common import audit_create, date_range, move_status, require_count
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.season_profiles import get_profile

PLAN_STATUSES = ("draft", "approved", "published", "superseded", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("published", "cancelled"),
    "published": ("superseded",),
    "superseded": (),
    "cancelled": (),
}
MAX_PLAN_DAYS = 92

_SELECT = (
    "SELECT spn.*, prof.code AS profile_code, p.code AS plant_code,"
    " p.daily_capacity_grams FROM staffing_plans spn"
    " JOIN season_profiles prof ON prof.id = spn.profile_id"
    " JOIN plants p ON p.id = spn.plant_id"
)


@mutation
def create_plan(
    db: Database,
    actor: str,
    code: str,
    profile_code: str,
    period_start: str,
    period_end: str,
    base_pieces_per_day: int,
    base_grams_per_day: int,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "staffing_plans", code, "staffing plan")
    profile = get_profile(db, profile_code)
    if profile["status"] != "active":
        raise StateError(f"profile {profile_code} is {profile['status']}; plans need active")
    start, end = v.parse_period(period_start, period_end)
    date_range(start, end, MAX_PLAN_DAYS, "plan period")
    if start.isoformat() < str(profile["starts_on"]) or end.isoformat() > str(profile["ends_on"]):
        raise ValidationError(
            f"plan period must sit inside profile {profile_code}"
            f" {profile['starts_on']}..{profile['ends_on']}"
        )
    require_count(base_pieces_per_day, "base pieces per day", 0, 10000000)
    require_count(base_grams_per_day, "base grams per day", 0, 1000000000)
    if (base_pieces_per_day == 0) != (base_grams_per_day == 0):
        raise ValidationError("base load needs both pieces and grams, or neither")
    cursor = db.execute(
        "INSERT INTO staffing_plans (code, profile_id, plant_id, period_start,"
        " period_end, base_pieces_per_day, base_grams_per_day, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            profile["id"],
            profile["plant_id"],
            start.isoformat(),
            end.isoformat(),
            base_pieces_per_day,
            base_grams_per_day,
            actor,
            utc_now(),
        ),
    )
    audit_create(db, actor, "staffing_plan", int(cursor.lastrowid or 0), {"code": code})
    return get_plan(db, code)


def get_plan(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE spn.code = ?", code, "staffing plan")
    row["lines"] = db.query(
        "SELECT * FROM staffing_plan_lines WHERE plan_id = ? ORDER BY plan_date, role", (row["id"],)
    )
    row["total_cost_cents"] = sum(int(line["cost_cents"]) for line in row["lines"])
    row["total_staff_days"] = sum(int(line["planned_staff"]) for line in row["lines"])
    return row


def list_plans(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, PLAN_STATUSES)
    return list_select(
        db,
        _SELECT,
        "spn.period_start, spn.code",
        limit,
        ("p.code", plant_code),
        ("spn.status", status),
    )


@mutation
def approve_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    if actor == str(plan["created_by"]):
        raise StateError(f"plan {code} was created by {actor}; approval needs a second person")
    if not plan["lines"]:
        raise StateError(f"plan {code} has no derived lines; derive before approving")
    move_status(
        db,
        actor,
        "staffing_plans",
        "staffing_plan",
        plan,
        code,
        "approved",
        _TRANSITIONS,
        extra={"approved_by": actor},
    )
    return get_plan(db, code)


@mutation
def publish_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    if plan["status"] != "approved":
        raise StateError(f"plan {code} is {plan['status']}; only approved publishes")
    overlapping = db.query(
        "SELECT id, code, status FROM staffing_plans WHERE plant_id = ? AND id != ?"
        " AND status = 'published' AND period_start <= ? AND period_end >= ?",
        (plan["plant_id"], plan["id"], plan["period_end"], plan["period_start"]),
    )
    for old in overlapping:
        move_status(
            db,
            actor,
            "staffing_plans",
            "staffing_plan",
            old,
            str(old["code"]),
            "superseded",
            _TRANSITIONS,
        )
    move_status(db, actor, "staffing_plans", "staffing_plan", plan, code, "published", _TRANSITIONS)
    return get_plan(db, code)


@mutation
def cancel_plan(db: Database, actor: str, code: str) -> Row:
    plan = get_plan(db, code)
    move_status(db, actor, "staffing_plans", "staffing_plan", plan, code, "cancelled", _TRANSITIONS)
    return get_plan(db, code)
