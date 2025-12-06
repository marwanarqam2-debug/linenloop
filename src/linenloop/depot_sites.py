"""Depots and their shift patterns.

A depot is the laundry's customer site in transport terms: dock
doors and yard bays say what vehicles it can turn around, lockers
and showers say what welfare services it can host. A shift pattern
is one roster shape on that depot -- early, late, nights, rotating
or weekend -- with a headcount and the uniform sets each person on
it needs, which is the demand every programme in this round is
sized against. Overnight patterns are ordinary here: an end at or
before the start means the shift crosses midnight, and the stored
``shift_minutes`` is derived once so no reader re-derives it. One
live pattern per depot, kind, start and weekday set may stand, so
two rosters cannot quietly double-count the same crew. A depot
closes only when nothing live hangs off it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.depot_common import (
    require_count,
    stamp,
)
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    require_active_row,
)

DEPOT_KINDS = ("road_freight", "parcel", "warehouse", "cold_store", "cross_dock")
DEPOT_STATUSES = ("draft", "active", "suspended", "closed")
_DEPOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("suspended", "closed"),
    "suspended": ("active", "closed"),
    "closed": (),
}
SHIFT_KINDS = ("early", "late", "nights", "rotating", "weekend")
SHIFT_STATUSES = ("active", "suspended", "retired")
_SHIFT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
MAX_SHIFT_MINUTES = 960

_DEPOT_SELECT = "SELECT x.* FROM depot_sites x"
_SHIFT_SELECT = (
    "SELECT x.*, d.code AS depot_code FROM depot_shift_patterns x"
    " JOIN depot_sites d ON d.id = x.depot_id"
)


@mutation
def add_depot(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    region: str = "",
    dock_doors: int = 0,
    yard_bays: int = 0,
    locker_count: int = 0,
    shower_count: int = 0,
) -> Row:
    create_coded(
        db,
        actor,
        "depot_sites",
        "depot_site",
        "depot",
        {
            "code": v.require_code(code, "depot code"),
            "name": v.require_text(name, "depot name"),
            "kind": v.require_choice(kind, DEPOT_KINDS, "depot kind"),
            "region": v.optional_text(region, "region", 100),
            "dock_doors": require_count(dock_doors, "dock doors"),
            "yard_bays": require_count(yard_bays, "yard bays"),
            "locker_count": require_count(locker_count, "locker count"),
            "shower_count": require_count(shower_count, "shower count"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_depot(db, code)


def depot_row(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _DEPOT_SELECT, code, "depot")


def require_active_depot(db: Database, code: str) -> Row:
    depot = depot_row(db, code)
    require_active_row(depot, "depot", code)
    return depot


def get_depot(db: Database, code: str) -> Row:
    depot = depot_row(db, code)
    depot["shifts"] = list_child_rows(db, "depot_shift_patterns", "depot_id", int(depot["id"]), 500)
    depot["shift_headcount"] = sum(
        int(shift["headcount"]) for shift in depot["shifts"] if shift["status"] == "active"
    )
    depot["sets_needed"] = sum(
        int(shift["headcount"]) * int(shift["sets_per_person"])
        for shift in depot["shifts"]
        if shift["status"] == "active"
    )
    return depot


def list_depots(
    db: Database, status: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DEPOT_STATUSES)
    kind_clean = v.require_choice(kind, DEPOT_KINDS, "depot kind") if kind else None
    return list_select(
        db, _DEPOT_SELECT, "x.code", limit, ("x.status", cleaned), ("x.kind", kind_clean)
    )


@mutation
def set_depot_status(db: Database, actor: str, code: str, status: str) -> Row:
    depot = depot_row(db, code)
    if status.strip().lower() == "closed":
        live = db.query_one(
            "SELECT (SELECT COUNT(*) FROM depot_shift_patterns"
            " WHERE depot_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM depot_uniform_programmes"
            " WHERE depot_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM depot_cold_programmes"
            " WHERE depot_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM depot_agency_kits"
            " WHERE depot_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM depot_welfare_services"
            " WHERE depot_id = ? AND status = 'active') AS n",
            (depot["id"],) * 5,
        )
        if live and int(live["n"]):
            raise ConflictError(
                f"depot {code} still has {live['n']} live shift(s), programme(s),"
                " kit(s) or service(s); retire them before closing"
            )
    move_status(db, actor, "depot_sites", "depot_site", "depot", depot, status, _DEPOT_TRANSITIONS)
    return get_depot(db, code)


def shift_minutes(starts_at: str, ends_at: str) -> int:
    """Length of one shift; an end at/before the start crosses midnight."""
    start = v.require_time(starts_at, "shift start")
    end = v.require_time(ends_at, "shift end")
    start_min = int(start[:2]) * 60 + int(start[3:])
    end_min = int(end[:2]) * 60 + int(end[3:])
    minutes = (end_min - start_min) % (24 * 60)
    if minutes == 0:
        raise ValidationError(f"shift {start}..{end} has no length; state a real pattern")
    if minutes > MAX_SHIFT_MINUTES:
        raise ValidationError(
            f"shift {start}..{end} runs {minutes} minutes, over the"
            f" {MAX_SHIFT_MINUTES}-minute pattern ceiling"
        )
    return minutes


@mutation
def add_shift(
    db: Database,
    actor: str,
    code: str,
    depot_code: str,
    name: str,
    kind: str,
    starts_at: str,
    ends_at: str,
    weekdays: str,
    headcount: int,
    sets_per_person: int = 1,
) -> Row:
    code = v.require_code(code, "shift pattern code")
    kind_clean = v.require_choice(kind, SHIFT_KINDS, "shift kind")
    minutes = shift_minutes(starts_at, ends_at)
    days = v.format_weekdays(v.parse_weekdays(weekdays))
    depot = require_active_depot(db, depot_code)
    live = db.query_one(
        "SELECT code FROM depot_shift_patterns WHERE depot_id = ? AND kind = ?"
        " AND starts_at = ? AND weekdays = ? AND status IN ('active', 'suspended')",
        (depot["id"], kind_clean, starts_at.strip(), days),
    )
    if live:
        raise ConflictError(
            f"depot {depot_code} already runs live {kind_clean} pattern {live['code']}"
            f" from {starts_at} on {days}; retire it first"
        )
    create_coded(
        db,
        actor,
        "depot_shift_patterns",
        "depot_shift_pattern",
        "shift pattern",
        {
            "code": code,
            "depot_id": int(depot["id"]),
            "name": v.require_text(name, "shift pattern name"),
            "kind": kind_clean,
            "starts_at": starts_at.strip(),
            "ends_at": ends_at.strip(),
            "shift_minutes": minutes,
            "weekdays": days,
            "headcount": require_count(headcount, "headcount", 1),
            "sets_per_person": require_count(sets_per_person, "sets per person", 1, 14),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_shift(db, code)


def get_shift(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SHIFT_SELECT, code, "shift pattern")


def list_shifts(
    db: Database, depot_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, SHIFT_STATUSES)
    return list_select(
        db,
        _SHIFT_SELECT,
        "d.code, x.starts_at, x.code",
        limit,
        ("d.code", depot_code or None),
        ("x.status", cleaned),
    )


@mutation
def set_shift_status(db: Database, actor: str, code: str, status: str) -> Row:
    shift = get_shift(db, code)
    if status.strip().lower() == "active":
        depot = depot_row(db, str(shift["depot_code"]))
        if depot["status"] != "active":
            raise StateError(
                f"shift pattern {code} cannot run while depot"
                f" {shift['depot_code']} is {depot['status']}"
            )
    move_status(
        db,
        actor,
        "depot_shift_patterns",
        "depot_shift_pattern",
        "shift pattern",
        shift,
        status,
        _SHIFT_TRANSITIONS,
    )
    return get_shift(db, code)
