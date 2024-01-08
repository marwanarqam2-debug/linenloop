"""Hotel occupancy forecasts: what a property expects to sell.

A forecast is a dated, sourced claim about occupied rooms per room
type at one site, served by one plant. It is drafted, lined, then
published; publishing is the commitment the demand derivation and
the staffing model read, so a published forecast is immutable --
correction is a revision that supersedes it, keeping the original
claim on record for variance scoring. Overlap is refused at publish
time: two published forecasts may not claim the same room type on
the same night, or demand would double-count the rooms.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.hospitality_common import (
    audit_create,
    date_range,
    require_bps,
    require_count,
    require_customer_site_plant,
    require_room_type,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_select

FORECAST_SOURCES = ("manual", "pms_import", "revenue_system", "group_block")
FORECAST_STATUSES = ("draft", "published", "superseded", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("published", "cancelled"),
    "published": ("superseded",),
    "superseded": (),
    "cancelled": (),
}
MAX_FORECAST_DAYS = 366

_SELECT = (
    "SELECT f.*, c.code AS customer_code, s.code AS site_code,"
    " p.code AS plant_code, old.code AS supersedes_code"
    " FROM occupancy_forecasts f JOIN customers c ON c.id = f.customer_id"
    " JOIN customer_sites s ON s.id = f.site_id"
    " JOIN plants p ON p.id = f.plant_id"
    " LEFT JOIN occupancy_forecasts old ON old.id = f.supersedes_id"
)


@mutation
def create_forecast(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    site_code: str,
    plant_code: str,
    name: str,
    period_start: str,
    period_end: str,
    source: str,
    confidence_bps: int,
) -> Row:
    code = v.require_code(code)
    ensure_new_code(db, "occupancy_forecasts", code, "occupancy forecast")
    customer, site, plant = require_customer_site_plant(db, customer_code, site_code, plant_code)
    start, end = v.parse_period(period_start, period_end)
    date_range(start, end, MAX_FORECAST_DAYS, "forecast period")
    cursor = db.execute(
        "INSERT INTO occupancy_forecasts (code, customer_id, site_id, plant_id, name,"
        " period_start, period_end, source, confidence_bps, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site["id"],
            plant["id"],
            v.require_text(name, "name"),
            start.isoformat(),
            end.isoformat(),
            v.require_choice(source, FORECAST_SOURCES, "source"),
            require_bps(confidence_bps, "confidence bps"),
            actor,
            utc_now(),
        ),
    )
    audit_create(
        db,
        actor,
        "occupancy_forecast",
        int(cursor.lastrowid or 0),
        {"code": code, "site": site_code},
    )
    return get_forecast(db, code)


def get_forecast(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE f.code = ?", code, "occupancy forecast")
    row["lines"] = forecast_lines(db, int(row["id"]))
    return row


def forecast_lines(db: Database, forecast_id: int) -> list[Row]:
    return db.query(
        "SELECT l.*, rt.code AS room_type_code, rt.rooms AS room_type_rooms"
        " FROM occupancy_forecast_lines l JOIN room_types rt ON rt.id = l.room_type_id"
        " WHERE l.forecast_id = ? ORDER BY l.stay_date, rt.code",
        (forecast_id,),
    )


def list_forecasts(
    db: Database,
    customer_code: str | None = None,
    site_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, FORECAST_STATUSES)
    return list_select(
        db,
        _SELECT,
        "f.period_start, f.code",
        limit,
        ("c.code", customer_code),
        ("s.code", site_code),
        ("f.status", status),
    )


def _validate_room_night(
    room_type: Row, occupied_rooms: int, arrivals: int, departures: int, guests: int
) -> None:
    """One room type on one night, against the rooms that exist."""
    rooms = int(room_type["rooms"])
    require_count(occupied_rooms, "occupied rooms", 0, rooms)
    require_count(arrivals, "arrivals", 0, rooms)
    require_count(departures, "departures", 0, rooms)
    require_count(guests, "guests", 0, rooms * 20)
    if occupied_rooms == 0 and guests != 0:
        raise ValidationError("guests must be 0 when no rooms are occupied")
    if arrivals > occupied_rooms and departures == 0 and occupied_rooms < rooms:
        # Arrivals beyond tonight's occupied rooms with nobody leaving
        # means rooms are double-sold; with departures it can be a
        # same-day turn, which the changeover rate already prices.
        raise ValidationError("arrivals exceed occupied rooms with no departures")


@mutation
def set_forecast_line(
    db: Database,
    actor: str,
    forecast_code: str,
    room_type_code: str,
    stay_date: str,
    occupied_rooms: int,
    arrivals: int,
    departures: int,
    guests: int,
    changeover_bps: int,
) -> Row:
    forecast = get_forecast(db, forecast_code)
    if forecast["status"] != "draft":
        raise StateError(
            f"forecast {forecast_code} is {forecast['status']}; lines change only in draft"
        )
    stay = v.parse_date(stay_date, "stay date")
    if not str(forecast["period_start"]) <= stay.isoformat() <= str(forecast["period_end"]):
        raise ValidationError(
            f"stay date {stay} is outside forecast period"
            f" {forecast['period_start']}..{forecast['period_end']}"
        )
    room_type = require_room_type(
        db, room_type_code, int(forecast["customer_id"]), int(forecast["site_id"])
    )
    _validate_room_night(room_type, occupied_rooms, arrivals, departures, guests)
    require_bps(changeover_bps, "changeover bps")
    db.execute(
        "INSERT INTO occupancy_forecast_lines (forecast_id, room_type_id, stay_date,"
        " occupied_rooms, arrivals, departures, guests, changeover_bps)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(forecast_id, room_type_id, stay_date) DO UPDATE SET"
        " occupied_rooms = excluded.occupied_rooms, arrivals = excluded.arrivals,"
        " departures = excluded.departures, guests = excluded.guests,"
        " changeover_bps = excluded.changeover_bps",
        (
            forecast["id"],
            room_type["id"],
            stay.isoformat(),
            occupied_rooms,
            arrivals,
            departures,
            guests,
            changeover_bps,
        ),
    )
    db.audit(
        actor,
        "occupancy_forecast.line",
        "occupancy_forecast",
        int(forecast["id"]),
        {
            "code": forecast_code,
            "room_type": room_type_code,
            "stay_date": stay.isoformat(),
        },
    )
    return get_forecast(db, forecast_code)
