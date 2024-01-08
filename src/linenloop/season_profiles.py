"""Seasonal staffing profiles: how a plant staffs a season.

A profile is a dated regime at one plant -- peak, shoulder,
off-peak, a festival fortnight -- carrying a demand multiplier for
the base load and, per role, the labour standard the staffing
derivation reads: pieces per hour, the role's share of the work,
crew bounds, shift length and hourly cost. Shares must sum to the
whole before a profile can activate, and two active profiles may
not claim the same plant days: a day has one regime.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.hospitality_common import (
    audit_create,
    move_status,
    require_bps,
    require_cents,
    require_count,
)
from linenloop.plants import require_active_plant
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.staff import STAFF_ROLES

SEASON_KINDS = ("peak", "shoulder", "off_peak", "event", "closure")
PROFILE_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
MAX_SEASON_DAYS = 366

_SELECT = (
    "SELECT sp.*, p.code AS plant_code FROM season_profiles sp JOIN plants p ON p.id = sp.plant_id"
)


@mutation
def create_profile(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    demand_multiplier_bps: int,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "season_profiles", code, "season profile")
    plant = require_active_plant(db, plant_code)
    start, end = v.parse_period(starts_on, ends_on)
    if (end - start).days + 1 > MAX_SEASON_DAYS:
        raise ValidationError(f"season spans more than {MAX_SEASON_DAYS} days")
    require_bps(demand_multiplier_bps, "demand multiplier bps", maximum=50000)
    if demand_multiplier_bps == 0 and kind != "closure":
        raise ValidationError("a zero demand multiplier is a closure season")
    cursor = db.execute(
        "INSERT INTO season_profiles (code, plant_id, name, kind, starts_on, ends_on,"
        " demand_multiplier_bps, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant["id"],
            v.require_text(name, "name"),
            v.require_choice(kind, SEASON_KINDS, "kind"),
            start.isoformat(),
            end.isoformat(),
            demand_multiplier_bps,
            actor,
            utc_now(),
        ),
    )
    audit_create(db, actor, "season_profile", int(cursor.lastrowid or 0), {"code": code})
    return get_profile(db, code)


def get_profile(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE sp.code = ?", code, "season profile")
    row["roles"] = db.query(
        "SELECT * FROM season_role_standards WHERE profile_id = ? ORDER BY role", (row["id"],)
    )
    row["share_bps_total"] = sum(int(role["share_bps"]) for role in row["roles"])
    return row


def list_profiles(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, PROFILE_STATUSES)
    return list_select(
        db, _SELECT, "sp.starts_on, sp.code", limit, ("p.code", plant_code), ("sp.status", status)
    )


@mutation
def set_role_standard(
    db: Database,
    actor: str,
    profile_code: str,
    role: str,
    pieces_per_hour: int,
    share_bps: int,
    min_staff: int,
    max_staff: int,
    shift_minutes: int,
    hourly_cost_cents: int,
) -> Row:
    profile = get_profile(db, profile_code)
    if profile["status"] != "draft":
        raise StateError(
            f"profile {profile_code} is {profile['status']}; standards change only in draft"
        )
    role = v.require_choice(role, STAFF_ROLES, "role")
    require_count(pieces_per_hour, "pieces per hour", 1, 1000000)
    require_bps(share_bps, "share bps")
    if share_bps == 0:
        raise ValidationError("a role standard with zero share does no work; omit it")
    require_count(min_staff, "minimum staff", 0, 10000)
    require_count(max_staff, "maximum staff", 1, 10000)
    if max_staff < min_staff:
        raise ValidationError("maximum staff must not be below minimum staff")
    require_count(shift_minutes, "shift minutes", 60, 960)
    require_cents(hourly_cost_cents, "hourly cost")
    others = sum(int(row["share_bps"]) for row in profile["roles"] if row["role"] != role)
    if others + share_bps > 10000:
        raise ValidationError(
            f"role shares would total {others + share_bps} bps; the whole is 10000"
        )
    db.execute(
        "INSERT INTO season_role_standards (profile_id, role, pieces_per_hour,"
        " share_bps, min_staff, max_staff, shift_minutes, hourly_cost_cents)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(profile_id, role) DO UPDATE SET"
        " pieces_per_hour = excluded.pieces_per_hour, share_bps = excluded.share_bps,"
        " min_staff = excluded.min_staff, max_staff = excluded.max_staff,"
        " shift_minutes = excluded.shift_minutes,"
        " hourly_cost_cents = excluded.hourly_cost_cents",
        (
            profile["id"],
            role,
            pieces_per_hour,
            share_bps,
            min_staff,
            max_staff,
            shift_minutes,
            hourly_cost_cents,
        ),
    )
    db.audit(
        actor,
        "season_profile.role",
        "season_profile",
        int(profile["id"]),
        {"code": profile_code, "role": role},
    )
    return get_profile(db, profile_code)


@mutation
def set_profile_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, PROFILE_STATUSES, "status")
    profile = get_profile(db, code)
    if status == "active":
        if not profile["roles"]:
            raise StateError(f"profile {code} has no role standards")
        if int(profile["share_bps_total"]) != 10000:
            raise StateError(
                f"profile {code} role shares total {profile['share_bps_total']} bps;"
                " activation needs exactly 10000"
            )
        clash = db.query_one(
            "SELECT code FROM season_profiles WHERE plant_id = ? AND id != ?"
            " AND status = 'active' AND starts_on <= ? AND ends_on >= ?"
            " ORDER BY starts_on LIMIT 1",
            (profile["plant_id"], profile["id"], profile["ends_on"], profile["starts_on"]),
        )
        if clash:
            raise ConflictError(f"profile {code} overlaps active {clash['code']} at this plant")
    if status == "retired":
        live_plans = db.query_one(
            "SELECT COUNT(*) AS n FROM staffing_plans WHERE profile_id = ?"
            " AND status IN ('approved', 'published')",
            (profile["id"],),
        )
        if live_plans and int(live_plans["n"]) > 0:
            raise StateError(
                f"profile {code} still carries {live_plans['n']} live staffing plan(s)"
            )
    move_status(db, actor, "season_profiles", "season_profile", profile, code, status, _TRANSITIONS)
    return get_profile(db, code)
