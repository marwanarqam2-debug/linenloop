"""Towel exchange points: where guests swap soiled for clean.

A point belongs to one programme, has a handling capacity the
exchange recording enforces, and can close and reopen without
disturbing the pool it serves.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.hospitality_common import audit_create, move_status, require_count
from linenloop.records import ensure_new_code, fetch_by_code, list_select
from linenloop.towel_programmes import _POINT_SELECT, get_programme

POINT_STATUSES = ("active", "closed")
_POINT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("closed",),
    "closed": ("active",),
}


@mutation
def add_exchange_point(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    name: str,
    location_label: str,
    capacity_pieces: int,
    opened_on: str,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "towel_exchange_points", code, "exchange point")
    programme = get_programme(db, programme_code)
    if programme["status"] == "ended":
        raise StateError(f"programme {programme_code} has ended")
    require_count(capacity_pieces, "capacity pieces", 1, 1000000)
    cursor = db.execute(
        "INSERT INTO towel_exchange_points (code, programme_id, name, location_label,"
        " capacity_pieces, opened_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            v.require_text(name, "name"),
            v.require_text(location_label, "location"),
            capacity_pieces,
            v.parse_date(opened_on, "opened on").isoformat(),
            utc_now(),
        ),
    )
    audit_create(
        db,
        actor,
        "towel_exchange_point",
        int(cursor.lastrowid or 0),
        {"code": code, "programme": programme_code},
    )
    return get_exchange_point(db, code)


def get_exchange_point(db: Database, code: str) -> Row:
    return fetch_by_code(db, _POINT_SELECT + " WHERE ep.code = ?", code, "exchange point")


def list_exchange_points(
    db: Database, programme_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, POINT_STATUSES)
    return list_select(
        db, _POINT_SELECT, "ep.code", limit, ("tp.code", programme_code), ("ep.status", status)
    )


@mutation
def set_exchange_point_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, POINT_STATUSES, "status")
    point = get_exchange_point(db, code)
    if status == "active":
        programme = get_programme(db, str(point["programme_code"]))
        if programme["status"] == "ended":
            raise StateError(f"programme {point['programme_code']} has ended")
    move_status(
        db,
        actor,
        "towel_exchange_points",
        "towel_exchange_point",
        point,
        code,
        status,
        _POINT_TRANSITIONS,
    )
    return get_exchange_point(db, code)
