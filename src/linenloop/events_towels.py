"""Gym and spa towel depth: membership-driven demand, peak profiles.

A gym does not book towels per event; it holds a depth. Members
visit at a stated rate, take a stated number of towels per visit,
and peak days (the January Monday, the Saturday spa rush) multiply
demand by a stated peak factor. Required depth covers peak daily
demand across the laundry turnaround, plus a safety margin, every
step rounding up so the shelf never plans to be empty. Membership
snapshots record what actually happened -- members, visits, towels
used -- and the depth report re-bases on the latest snapshot, so
growth shows up as a shortfall before it shows up as complaints.
Rates are milli-units (1500 = 1.5 visits) so no float ever enters.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.events_common import (
    TOWEL_VENUE_KINDS,
    audit,
    ceil_div,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    ratio_bps,
    require_count,
    stamp,
)
from linenloop.events_venues import get_venue
from linenloop.items import get_item
from linenloop.records import check_transition, record_status_change

_SELECT = (
    "SELECT x.*, v.code AS venue_code, v.kind AS venue_kind, i.code AS item_code"
    " FROM events_towel_profiles x JOIN events_venues v ON v.id = x.venue_id"
    " JOIN items i ON i.id = x.item_id"
)
STATUSES = ("active", "retired")
_TRANSITIONS = {"active": ("retired",), "retired": ()}
TOWEL_CATEGORIES = ("towel", "bath_mat")


@mutation
def add_towel_profile(
    db: Database,
    actor: str,
    code: str,
    venue_code: str,
    item_code: str,
    members: int,
    visits_per_member_week_milli: int,
    towels_per_visit_milli: int,
    peak_bps: int,
    peak_days: str,
    turnaround_days: int,
    safety_bps: int = 0,
    par_stock: int = 0,
) -> Row:
    """State a gym/spa towel demand profile; every rate explicit."""
    code = v.require_code(code, "towel profile code")
    venue = get_venue(db, venue_code)
    if venue["kind"] not in TOWEL_VENUE_KINDS:
        raise ValidationError(
            f"venue {venue_code} is a {venue['kind']}; towel depth belongs on"
            f" {'/'.join(TOWEL_VENUE_KINDS)} venues"
        )
    if venue["status"] != "active":
        raise StateError(f"venue {venue_code} is {venue['status']}; profiles need it active")
    item = get_item(db, item_code)
    if item["category"] not in TOWEL_CATEGORIES:
        raise ValidationError(
            f"item {item_code} is a {item['category']}; towel depth tracks"
            f" {'/'.join(TOWEL_CATEGORIES)} items"
        )
    days = v.parse_weekdays(peak_days, "peak days")
    existing = db.query_one(
        "SELECT code FROM events_towel_profiles WHERE venue_id = ? AND item_id = ?",
        (venue["id"], item["id"]),
    )
    if existing:
        raise ConflictError(
            f"venue {venue_code} already has a towel profile for {item_code}: {existing['code']}"
        )
    create_row(
        db,
        actor,
        "events_towel_profiles",
        "events_towel_profile",
        "towel profile",
        {
            "code": code,
            "venue_id": venue["id"],
            "item_id": item["id"],
            "members": require_count(members, "members", 1),
            "visits_per_member_week_milli": v.require_strict_int(
                visits_per_member_week_milli, "visits per member per week (milli)", 1, 21000
            ),
            "towels_per_visit_milli": v.require_strict_int(
                towels_per_visit_milli, "towels per visit (milli)", 1, 5000
            ),
            "peak_bps": v.require_strict_int(peak_bps, "peak bps", BPS_WHOLE, 40000),
            "peak_days": v.format_weekdays(days),
            "turnaround_days": v.require_strict_int(turnaround_days, "turnaround days", 1, 14),
            "safety_bps": v.require_strict_int(safety_bps, "safety bps", 0, BPS_WHOLE),
            "par_stock": require_count(par_stock, "par stock"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "venue": venue_code, "item": item_code},
    )
    return get_towel_profile(db, code)


def get_towel_profile(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "towel profile")
    row["snapshots"] = db.query(
        "SELECT * FROM events_membership_snapshots WHERE profile_id = ?"
        " ORDER BY on_date DESC LIMIT 12",
        (row["id"],),
    )
    return row


def list_towel_profiles(db: Database, venue_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    venue_id = int(get_venue(db, venue_code)["id"]) if venue_code else None
    return list_rows(db, _SELECT, "x.code", limit, ("x.venue_id", venue_id))


@mutation
def retire_towel_profile(db: Database, actor: str, code: str) -> Row:
    row = get_towel_profile(db, code)
    check_transition(str(row["status"]), "retired", _TRANSITIONS, "towel profile", code)
    record_status_change(
        db, actor, "events_towel_profiles", "events_towel_profile", code, row, "retired"
    )
    return get_towel_profile(db, code)


@mutation
def record_membership_snapshot(
    db: Database,
    actor: str,
    profile_code: str,
    on_date: str,
    members: int,
    visits: int,
    towels_used: int,
) -> dict[str, object]:
    """Record a day's membership reality against the profile.

    Towels used beyond five per visit is a counting error, not
    demand; visits beyond three per member per day likewise. The
    snapshot reports the actual towels-per-visit rate and its
    variance from the profile in basis points.
    """
    profile = get_towel_profile(db, profile_code)
    if profile["status"] != "active":
        raise StateError(f"towel profile {profile_code} is retired")
    day = v.parse_date(on_date, "on")
    members = require_count(members, "members", 1)
    visits = require_count(visits, "visits")
    towels_used = require_count(towels_used, "towels used")
    if visits > members * 3:
        raise ValidationError(f"{visits} visits for {members} members exceeds 3 per member")
    if towels_used > visits * 5:
        raise ValidationError(
            f"{towels_used} towels for {visits} visits exceeds 5 towels per visit"
        )
    if visits == 0 and towels_used:
        raise ValidationError("towels were used with no visits recorded")
    existing = db.query_one(
        "SELECT id FROM events_membership_snapshots WHERE profile_id = ? AND on_date = ?",
        (profile["id"], day.isoformat()),
    )
    if existing:
        raise ConflictError(f"profile {profile_code} already has a snapshot on {on_date}")
    insert_child_row(
        db,
        "events_membership_snapshots",
        {
            "profile_id": profile["id"],
            "on_date": day.isoformat(),
            "members": members,
            "visits": visits,
            "towels_used": towels_used,
            "actor": actor,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "events_towel_profile.snapshot",
        "events_towel_profile",
        int(profile["id"]),
        {"code": profile_code, "on_date": day.isoformat()},
    )
    actual_milli = ceil_div(towels_used * 1000, visits) if visits else 0
    return {
        "profile_code": profile_code,
        "on_date": day.isoformat(),
        "members": members,
        "visits": visits,
        "towels_used": towels_used,
        "actual_towels_per_visit_milli": actual_milli,
        "profile_towels_per_visit_milli": profile["towels_per_visit_milli"],
        "variance_bps": ratio_bps(
            actual_milli - int(profile["towels_per_visit_milli"]),
            int(profile["towels_per_visit_milli"]),
        ),
        "member_growth_bps": ratio_bps(members - int(profile["members"]), int(profile["members"])),
    }


def towel_depth(db: Database, profile_code: str, on_date: str) -> dict[str, object]:
    """Required towel depth for a date, against par stock.

    Membership re-bases on the latest snapshot on or before the
    date (named in the result, never silently). Peak days apply
    the peak factor; other days plan at average demand. Every
    division ceils: depth is a promise to have a towel.
    """
    profile = get_towel_profile(db, profile_code)
    day = v.parse_date(on_date, "on")
    snapshot = db.query_one(
        "SELECT * FROM events_membership_snapshots WHERE profile_id = ?"
        " AND on_date <= ? ORDER BY on_date DESC LIMIT 1",
        (profile["id"], day.isoformat()),
    )
    members = int(snapshot["members"]) if snapshot else int(profile["members"])
    member_source = f"snapshot {snapshot['on_date']}" if snapshot else "profile"
    daily = ceil_div(
        members
        * int(profile["visits_per_member_week_milli"])
        * int(profile["towels_per_visit_milli"]),
        7 * 1000 * 1000,
    )
    peak_days = v.parse_weekdays(str(profile["peak_days"]), "peak days")
    is_peak = day.weekday() in peak_days
    planned_daily = ceil_div(daily * int(profile["peak_bps"]), BPS_WHOLE) if is_peak else daily
    required = ceil_div(
        planned_daily * int(profile["turnaround_days"]) * (BPS_WHOLE + int(profile["safety_bps"])),
        BPS_WHOLE,
    )
    par = int(profile["par_stock"])
    shortfall = max(0, required - par)
    return {
        "profile_code": profile_code,
        "venue_code": profile["venue_code"],
        "item_code": profile["item_code"],
        "on_date": day.isoformat(),
        "weekday": ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[day.weekday()],
        "is_peak_day": is_peak,
        "members": members,
        "member_source": member_source,
        "average_daily_demand": daily,
        "planned_daily_demand": planned_daily,
        "turnaround_days": profile["turnaround_days"],
        "safety_bps": profile["safety_bps"],
        "required_depth": required,
        "par_stock": par,
        "shortfall": shortfall,
        "has_shortfall": shortfall > 0,
    }
