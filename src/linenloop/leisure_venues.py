"""Leisure venues: stadiums, arenas, gyms, spas and their zones.

A venue is the capacity everything else is checked against: a
fixture crowd may not pass it, hospitality is a subset of it,
and zone capacities apportion it without exceeding it. Closing
or refurbishing a venue is refused while fixtures are still
scheduled there, because a calendar that names a shut stadium
is how matchday linen goes to the wrong gate.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.leisure_common import (
    insert_child_row,
    ratio_bps,
    require_count,
    stamp,
)
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_child_rows,
    list_select,
    move_status,
    sum_query,
)

VENUE_KINDS = ("stadium", "arena", "gym", "spa", "leisure_centre")
VENUE_STATUSES = ("active", "refurbishment", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("refurbishment", "closed"),
    "refurbishment": ("active", "closed"),
    "closed": (),
}

_SELECT = "SELECT x.* FROM leisure_venues x"


@mutation
def add_venue(
    db: Database,
    actor: str,
    code: str,
    name: str,
    venue_kind: str,
    capacity: int,
    city: str = "",
    hospitality_capacity: int = 0,
    changing_rooms: int = 0,
) -> Row:
    code = v.require_code(code, "venue code")
    kind = v.require_choice(venue_kind, VENUE_KINDS, "venue kind")
    seats = require_count(capacity, "capacity", 1)
    hospitality = require_count(hospitality_capacity, "hospitality capacity")
    if hospitality > seats:
        raise ValidationError(f"hospitality capacity {hospitality} exceeds venue capacity {seats}")
    create_coded(
        db,
        actor,
        "leisure_venues",
        "leisure_venue",
        "venue",
        {
            "code": code,
            "name": v.require_text(name, "venue name"),
            "venue_kind": kind,
            "city": v.optional_text(city, "city"),
            "capacity": seats,
            "hospitality_capacity": hospitality,
            "changing_rooms": require_count(changing_rooms, "changing rooms"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_venue(db, code)


def get_venue(db: Database, code: str) -> Row:
    row = fetch_coded_row(db, _SELECT, code, "venue")
    row["hospitality_bps"] = ratio_bps(int(row["hospitality_capacity"]), int(row["capacity"]))
    row["zones"] = list_child_rows(db, "leisure_venue_zones", "venue_id", int(row["id"]), 10000)
    row["zone_capacity"] = sum(int(zone["capacity"]) for zone in row["zones"])
    return row


def list_venues(
    db: Database,
    venue_kind: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, VENUE_STATUSES)
    kind = v.require_choice(venue_kind, VENUE_KINDS, "venue kind") if venue_kind else None
    return list_select(db, _SELECT, "x.code", limit, ("x.venue_kind", kind), ("x.status", cleaned))


def require_active_venue(db: Database, code: str) -> Row:
    """The venue new fixtures and programmes may attach to."""
    venue = get_venue(db, code)
    if venue["status"] != "active":
        raise StateError(f"venue {code} is {venue['status']}; only an active venue takes work")
    return venue


@mutation
def set_venue_status(db: Database, actor: str, code: str, status: str) -> Row:
    venue = get_venue(db, code)
    target = v.require_choice(status, VENUE_STATUSES, "status")
    if target != "active":
        open_fixtures = sum_query(
            db,
            "SELECT COUNT(*) AS total FROM leisure_fixtures"
            " WHERE venue_id = ? AND status IN ('scheduled', 'confirmed', 'postponed')",
            (venue["id"],),
        )
        if open_fixtures:
            raise ConflictError(
                f"venue {code} still has {open_fixtures} open fixture(s);"
                " complete or cancel them before it leaves service"
            )
    move_status(db, actor, "leisure_venues", "leisure_venue", "venue", venue, target, _TRANSITIONS)
    return get_venue(db, code)


@mutation
def add_zone(
    db: Database,
    actor: str,
    venue_code: str,
    name: str,
    capacity: int,
    towel_points: int = 0,
) -> Row:
    """Apportion part of a venue's capacity to a named zone."""
    venue = require_active_venue(db, venue_code)
    zone_name = v.require_text(name, "zone name")
    seats = require_count(capacity, "zone capacity", 1)
    zoned = int(venue["zone_capacity"])
    if zoned + seats > int(venue["capacity"]):
        raise ConflictError(
            f"zones would total {zoned + seats} seats, past venue {venue_code}"
            f" capacity {venue['capacity']}"
        )
    if any(str(zone["name"]).lower() == zone_name.lower() for zone in venue["zones"]):
        raise ConflictError(f"venue {venue_code} already has a zone named {zone_name}")
    insert_child_row(
        db,
        "leisure_venue_zones",
        {
            "venue_id": int(venue["id"]),
            "name": zone_name,
            "capacity": seats,
            "towel_points": require_count(towel_points, "towel points"),
        },
    )
    audit_row(
        db,
        actor,
        "leisure_venue.zone_add",
        "leisure_venue",
        int(venue["id"]),
        {"code": venue_code, "zone": zone_name, "capacity": seats},
    )
    return get_venue(db, venue_code)
