"""Occupancy actuals and forecast variance.

Actuals are the property's own record of the night, kept apart
from any forecast so the same night can score a draft claim, its
revision, and next year's plan. Corrections are history rows, not
silent edits: the variance a manager saw yesterday must be
reproducible, and a corrected actual that moves it says why.
Variance is signed and exact -- bias, mean absolute error and MAPE
in integer milli-rooms / basis points, with undefined rates (a
zero-actual night) counted and named, never averaged away.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, ValidationError
from linenloop.hospitality_common import (
    parse_period_bounded,
    require_active_customer,
    require_active_site,
    require_room_type,
)
from linenloop.occupancy import _validate_room_night
from linenloop.records import list_select

ACTUAL_SOURCES = ("pms_import", "manual", "night_audit")

_SELECT = (
    "SELECT a.*, c.code AS customer_code, s.code AS site_code,"
    " rt.code AS room_type_code, rt.rooms AS room_type_rooms"
    " FROM occupancy_actuals a JOIN customers c ON c.id = a.customer_id"
    " JOIN customer_sites s ON s.id = a.site_id"
    " JOIN room_types rt ON rt.id = a.room_type_id"
)


@mutation
def record_actual(
    db: Database,
    actor: str,
    customer_code: str,
    site_code: str,
    room_type_code: str,
    stay_date: str,
    occupied_rooms: int,
    arrivals: int,
    departures: int,
    guests: int,
    source: str,
) -> Row:
    # Actuals anchor to customer/site only; no plant is involved in
    # what the property sold, so resolve those two directly.
    customer = require_active_customer(db, customer_code)
    site = require_active_site(db, customer_code, site_code)
    room_type = require_room_type(db, room_type_code, int(customer["id"]), int(site["id"]))
    stay = v.parse_date(stay_date, "stay date")
    _validate_room_night(room_type, occupied_rooms, arrivals, departures, guests)
    if db.query_one(
        "SELECT id FROM occupancy_actuals WHERE room_type_id = ? AND stay_date = ?",
        (room_type["id"], stay.isoformat()),
    ):
        raise ConflictError(
            f"actual already recorded for {room_type_code} on {stay}; correct it instead"
        )
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO occupancy_actuals (customer_id, site_id, room_type_id, stay_date,"
        " occupied_rooms, arrivals, departures, guests, source, recorded_by,"
        " created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            customer["id"],
            site["id"],
            room_type["id"],
            stay.isoformat(),
            occupied_rooms,
            arrivals,
            departures,
            guests,
            v.require_choice(source, ACTUAL_SOURCES, "source"),
            actor,
            now,
            now,
        ),
    )
    actual_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "occupancy_actual.record",
        "occupancy_actual",
        actual_id,
        {
            "room_type": room_type_code,
            "stay_date": stay.isoformat(),
            "occupied_rooms": occupied_rooms,
        },
    )
    return get_actual(db, room_type_code, stay.isoformat())


def get_actual(db: Database, room_type_code: str, stay_date: str) -> Row:
    stay = v.parse_date(stay_date, "stay date")
    row = db.query_one(
        _SELECT + " WHERE rt.code = ? AND a.stay_date = ?",
        (v.require_code(room_type_code, "room type code"), stay.isoformat()),
    )
    if row is None:
        raise NotFoundError(f"no actual for {room_type_code} on {stay}")
    row["corrections"] = db.query(
        "SELECT * FROM occupancy_actual_corrections WHERE actual_id = ? ORDER BY id", (row["id"],)
    )
    return row


@mutation
def correct_actual(
    db: Database,
    actor: str,
    room_type_code: str,
    stay_date: str,
    occupied_rooms: int,
    guests: int,
    reason: str,
) -> Row:
    actual = get_actual(db, room_type_code, stay_date)
    reason = v.require_text(reason, "reason")
    room_type = {"rooms": actual["room_type_rooms"]}
    _validate_room_night(
        room_type, occupied_rooms, int(actual["arrivals"]), int(actual["departures"]), guests
    )
    if occupied_rooms == int(actual["occupied_rooms"]) and guests == int(actual["guests"]):
        raise ValidationError("correction changes nothing; the recorded actual stands")
    db.execute(
        "INSERT INTO occupancy_actual_corrections (actual_id, old_occupied_rooms,"
        " new_occupied_rooms, old_guests, new_guests, reason, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            actual["id"],
            actual["occupied_rooms"],
            occupied_rooms,
            actual["guests"],
            guests,
            reason,
            actor,
            utc_now(),
        ),
    )
    db.execute(
        "UPDATE occupancy_actuals SET occupied_rooms = ?, guests = ?, updated_at = ? WHERE id = ?",
        (occupied_rooms, guests, utc_now(), actual["id"]),
    )
    db.audit(
        actor,
        "occupancy_actual.correct",
        "occupancy_actual",
        int(actual["id"]),
        {"room_type": room_type_code, "stay_date": stay_date, "reason": reason},
    )
    return get_actual(db, room_type_code, stay_date)


def list_actuals(
    db: Database,
    customer_code: str | None = None,
    site_code: str | None = None,
    period_start: str | None = None,
    period_end: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if (period_start is None) != (period_end is None):
        raise ValidationError("period needs both --period-start and --period-end")
    start = end = None
    if period_start is not None and period_end is not None:
        start, end, _days = parse_period_bounded(period_start, period_end, 366)
    rows = list_select(
        db, _SELECT, "a.stay_date, rt.code", limit, ("c.code", customer_code), ("s.code", site_code)
    )
    if start is not None and end is not None:
        rows = [r for r in rows if start.isoformat() <= str(r["stay_date"]) <= end.isoformat()]
    return rows
