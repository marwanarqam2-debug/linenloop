"""Countries, regions and multi-country plant assignments.

A region groups countries for reporting; a country row carries the
operator-entered facts (ISO alpha-2, currency code, default
language, reference timezone) and nothing is inferred from them.
A plant assignment places one plant in one country in a stated role
(``primary`` or ``overflow``) from an effective date, carrying the
plant's local timezone for that assignment. Assignments are
effective-dated history: ending one stamps its last day, and a new
assignment for the same plant and role may not overlap an existing
range, so "which country and timezone was this plant in on the ship
date?" always has at most one answer per role.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.intl_common import (
    audit,
    create_row,
    currency_code,
    effective_range,
    get_row,
    iso2,
    language_tag,
    list_rows,
    overlaps,
    require_timezone,
    stamp,
)
from linenloop.plants import get_plant
from linenloop.records import check_transition, record_status_change

_REGION_SELECT = "SELECT x.* FROM intl_regions x"
_COUNTRY_SELECT = (
    "SELECT x.*, r.code AS region_code FROM intl_countries x"
    " JOIN intl_regions r ON r.id = x.region_id"
)
_ASSIGNMENT_SELECT = (
    "SELECT x.*, p.code AS plant_code, c.code AS country_code"
    " FROM intl_plant_assignments x"
    " JOIN plants p ON p.id = x.plant_id"
    " JOIN intl_countries c ON c.id = x.country_id"
)
ROLES = ("primary", "overflow")
COUNTRY_STATUSES = ("active", "retired")
_COUNTRY_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_region(db: Database, actor: str, code: str, name: str) -> Row:
    code = v.require_code(code, "region code")
    create_row(
        db,
        actor,
        "intl_regions",
        "intl_region",
        "region",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_region(db, code)


def get_region(db: Database, code: str) -> Row:
    return get_row(db, _REGION_SELECT, code, "region")


def list_regions(db: Database, limit: int = 500) -> list[Row]:
    v.check_listing(limit)
    return list_rows(db, _REGION_SELECT, "x.code", limit)


def require_active_region(db: Database, code: str) -> Row:
    region = get_region(db, code)
    if region["status"] != "active":
        raise StateError(f"region {code} is {region['status']}; new countries need active")
    return region


@mutation
def add_country(
    db: Database,
    actor: str,
    code: str,
    name: str,
    region_code: str,
    iso2_code: str,
    currency: str,
    default_language: str,
    timezone: str,
) -> Row:
    code = v.require_code(code, "country code")
    region = require_active_region(db, region_code)
    cleaned_iso2 = iso2(iso2_code)
    clash = db.query_one("SELECT code FROM intl_countries WHERE iso2 = ?", (cleaned_iso2,))
    if clash:
        raise ConflictError(f"iso2 {cleaned_iso2} already belongs to country {clash['code']}")
    create_row(
        db,
        actor,
        "intl_countries",
        "intl_country",
        "country",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "region_id": int(region["id"]),
            "iso2": cleaned_iso2,
            "currency_code": currency_code(currency),
            "default_language": language_tag(default_language, "default language"),
            "timezone": require_timezone(timezone),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "iso2": cleaned_iso2, "region": str(region["code"])},
    )
    return get_country(db, code)


def get_country(db: Database, code: str) -> Row:
    return get_row(db, _COUNTRY_SELECT, code, "country")


def list_countries(
    db: Database,
    region_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, COUNTRY_STATUSES)
    region_id: int | None = None
    if region_code:
        region_id = int(get_region(db, region_code)["id"])
    return list_rows(
        db,
        _COUNTRY_SELECT,
        "x.code",
        limit,
        ("x.region_id", region_id),
        ("x.status", cleaned),
    )


def require_active_country(db: Database, code: str) -> Row:
    country = get_country(db, code)
    if country["status"] != "active":
        raise StateError(f"country {code} is retired; new work needs an active country")
    return country


@mutation
def retire_country(db: Database, actor: str, code: str) -> Row:
    row = get_country(db, code)
    check_transition(str(row["status"]), "retired", _COUNTRY_TRANSITIONS, "country", code)
    live = db.query_one(
        "SELECT COUNT(*) AS n FROM intl_plant_assignments"
        " WHERE country_id = ? AND status = 'active'",
        (row["id"],),
    )
    if live and int(live["n"]):
        raise StateError(
            f"country {code} still has {live['n']} active plant assignment(s);"
            " end them before retiring"
        )
    record_status_change(db, actor, "intl_countries", "intl_country", code, row, "retired")
    return get_country(db, code)


def country_summary(db: Database, code: str) -> dict[str, object]:
    country = get_country(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM intl_plant_assignments a"
        "   WHERE a.country_id = ? AND a.status = 'active') AS assignments,"
        " (SELECT COUNT(*) FROM intl_transfers t"
        "   WHERE t.dest_country_id = ?) AS inbound_transfers,"
        " (SELECT COUNT(*) FROM intl_transfers t"
        "   WHERE t.origin_country_id = ?) AS outbound_transfers,"
        " (SELECT COUNT(*) FROM intl_delivery_windows w"
        "   WHERE w.country_id = ? AND w.status = 'active') AS windows",
        (country["id"], country["id"], country["id"], country["id"]),
    )
    return {**country, **(counts or {})}


@mutation
def add_assignment(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    country_code: str,
    role: str,
    timezone: str,
    effective_from: str,
    effective_to: str = "",
) -> Row:
    code = v.require_code(code, "assignment code")
    plant = get_plant(db, plant_code)
    if plant["status"] != "active":
        raise StateError(f"plant {plant_code} is {plant['status']}; assignments need active")
    country = require_active_country(db, country_code)
    cleaned_role = v.require_choice(role, ROLES, "assignment role")
    start, end = effective_range(effective_from, effective_to)
    existing = db.query(
        "SELECT code, effective_from, effective_to FROM intl_plant_assignments"
        " WHERE plant_id = ? AND role = ?",
        (plant["id"], cleaned_role),
    )
    for other in existing:
        other_start = date.fromisoformat(str(other["effective_from"]))
        other_end = (
            date.fromisoformat(str(other["effective_to"])) if other["effective_to"] else None
        )
        if overlaps(start, end, other_start, other_end):
            raise ConflictError(
                f"plant {plant_code} already has a {cleaned_role} assignment"
                f" {other['code']} overlapping {start}..{end or 'open'}"
            )
    create_row(
        db,
        actor,
        "intl_plant_assignments",
        "intl_assignment",
        "plant assignment",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "country_id": int(country["id"]),
            "role": cleaned_role,
            "timezone": require_timezone(timezone),
            "effective_from": start.isoformat(),
            "effective_to": end.isoformat() if end else "",
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "plant": plant_code, "country": country_code, "role": cleaned_role},
    )
    return get_assignment(db, code)


def get_assignment(db: Database, code: str) -> Row:
    return get_row(db, _ASSIGNMENT_SELECT, code, "plant assignment")


def list_assignments(
    db: Database,
    plant_code: str | None = None,
    country_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, ("active", "ended"))
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    country_id = int(get_country(db, country_code)["id"]) if country_code else None
    return list_rows(
        db,
        _ASSIGNMENT_SELECT,
        "x.effective_from, x.code",
        limit,
        ("x.plant_id", plant_id),
        ("x.country_id", country_id),
        ("x.status", cleaned),
    )


@mutation
def end_assignment(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    """End an assignment; ``on`` is its last effective day."""
    row = get_assignment(db, code)
    if row["status"] != "active":
        raise StateError(f"plant assignment {code} is already ended")
    last_day = v.parse_date(on, "end date")
    if last_day < date.fromisoformat(str(row["effective_from"])):
        raise StateError(
            f"assignment {code} cannot end on {last_day} before it starts {row['effective_from']}"
        )
    if row["effective_to"] and last_day > date.fromisoformat(str(row["effective_to"])):
        raise StateError(
            f"assignment {code} already ends {row['effective_to']};"
            " ending later would rewrite its stated range"
        )
    db.execute(
        "UPDATE intl_plant_assignments SET status = 'ended', effective_to = ?,"
        " ended_by = ?, ended_on = ?, end_reason = ? WHERE id = ?",
        (
            last_day.isoformat(),
            actor,
            last_day.isoformat(),
            v.require_text(reason, "end reason"),
            row["id"],
        ),
    )
    audit(
        db,
        actor,
        "intl_assignment.end",
        "intl_assignment",
        int(row["id"]),
        {"code": code, "last_day": last_day.isoformat()},
    )
    return get_assignment(db, code)


def assignment_on(db: Database, plant_id: int, country_id: int, on: date) -> Row | None:
    """The assignment placing a plant in a country on a date, if any."""
    return db.query_one(
        "SELECT * FROM intl_plant_assignments WHERE plant_id = ? AND country_id = ?"
        " AND effective_from <= ? AND (effective_to = '' OR effective_to >= ?)"
        " ORDER BY role LIMIT 1",
        (plant_id, country_id, on.isoformat(), on.isoformat()),
    )
