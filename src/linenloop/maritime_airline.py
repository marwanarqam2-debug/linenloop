"""Airline stations and blanket programmes.

A station states how many pieces it can handle in a day; a blanket
programme states, for one airline at one station, the par holding,
the standard uplift per flight, the unit price and the loss
charge. One active programme per airline, station and blanket
kind: two competing pars for the same blankets would make every
uplift figure ambiguous. Flight services live in
:mod:`linenloop.maritime_flights`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_common import (
    BLANKET_KINDS,
    change_status,
    create_row,
    get_row,
    require_cents,
    require_count,
    stamp,
)

STATION_SELECT = "SELECT x.* FROM maritime_airline_stations x"
PROGRAMME_SELECT = (
    "SELECT x.*, s.code AS station_code FROM maritime_blanket_programmes x"
    " JOIN maritime_airline_stations s ON s.id = x.station_id"
)
STATION_STATUSES = ("active", "closed")
PROGRAMME_STATUSES = ("active", "retired")
_STATION_TRANSITIONS = {"active": ("closed",), "closed": ("active",)}
_PROGRAMME_TRANSITIONS = {"active": ("retired",), "retired": ()}


@mutation
def add_station(
    db: Database,
    actor: str,
    code: str,
    name: str,
    airport_code: str,
    country: str,
    daily_capacity_pieces: int,
) -> Row:
    """Create an airline station with its daily piece capacity stated."""
    code = v.require_code(code, "station code")
    create_row(
        db,
        actor,
        "maritime_airline_stations",
        "maritime_airline_station",
        "station",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "airport_code": v.require_code(airport_code, "airport code"),
            "country": v.require_text(country, "country", 100),
            "daily_capacity_pieces": require_count(
                daily_capacity_pieces, "daily capacity pieces", 1
            ),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "airport_code": airport_code},
    )
    return get_station(db, code)


def get_station(db: Database, code: str) -> Row:
    return get_row(db, STATION_SELECT, code, "station")


def require_active_station(db: Database, code: str) -> Row:
    station = get_station(db, code)
    if station["status"] != "active":
        raise StateError(f"station {code} is closed; new programmes need an active station")
    return station


@mutation
def add_blanket_programme(
    db: Database,
    actor: str,
    code: str,
    airline: str,
    station_code: str,
    blanket_kind: str,
    par_count: int,
    uplift_per_flight: int,
    unit_price_cents: int,
    loss_charge_cents: int,
) -> Row:
    """Define one airline's blanket programme at one station."""
    code = v.require_code(code, "blanket programme code")
    station = require_active_station(db, station_code)
    airline = v.require_text(airline, "airline", 100)
    blanket_kind = v.require_choice(blanket_kind, BLANKET_KINDS, "blanket kind")
    par = require_count(par_count, "par count", 1)
    uplift = require_count(uplift_per_flight, "uplift per flight", 1)
    if uplift > par:
        raise ValidationError(f"uplift per flight ({uplift}) exceeds par count ({par})")
    existing = db.query_one(
        "SELECT code FROM maritime_blanket_programmes WHERE airline = ?"
        " AND station_id = ? AND blanket_kind = ? AND status = 'active'",
        (airline, station["id"], blanket_kind),
    )
    if existing:
        raise ConflictError(
            f"{airline} already has active {blanket_kind} programme "
            f"{existing['code']} at {station_code}"
        )
    create_row(
        db,
        actor,
        "maritime_blanket_programmes",
        "maritime_blanket_programme",
        "blanket programme",
        {
            "code": code,
            "airline": airline,
            "station_id": station["id"],
            "blanket_kind": blanket_kind,
            "par_count": par,
            "uplift_per_flight": uplift,
            "unit_price_cents": require_cents(unit_price_cents, "unit price", minimum=1),
            "loss_charge_cents": require_cents(loss_charge_cents, "loss charge", minimum=0),
            "status": "active",
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "airline": airline, "station": station_code},
    )
    return get_blanket_programme(db, code)


def get_blanket_programme(db: Database, code: str) -> Row:
    return get_row(db, PROGRAMME_SELECT, code, "blanket programme")


def station_detail(db: Database, code: str) -> Row:
    station = get_station(db, code)
    counts = db.query_one(
        "SELECT"
        " (SELECT COUNT(*) FROM maritime_blanket_programmes"
        "   WHERE station_id = ? AND status = 'active') AS active_programmes,"
        " (SELECT COUNT(*) FROM maritime_flight_services f"
        "   JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        "   WHERE p.station_id = ?"
        "   AND f.status IN ('planned', 'uplifted', 'returned')) AS open_flights,"
        " (SELECT COALESCE(SUM(f.loss_count), 0) FROM maritime_flight_services f"
        "   JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        "   WHERE p.station_id = ? AND f.status = 'closed') AS closed_losses",
        (station["id"], station["id"], station["id"]),
    )
    if counts:
        station.update(counts)
    return station


@mutation
def set_airline_status(db: Database, actor: str, kind: str, code: str, status: str) -> Row:
    """Close/reopen a station or retire a blanket programme."""
    chosen = v.require_choice(kind, ("station", "programme"), "kind")
    if chosen == "station":
        station = get_station(db, code)
        target = v.require_choice(status, STATION_STATUSES, "status")
        if target == "closed":
            live = db.query_one(
                "SELECT COUNT(*) AS n FROM maritime_flight_services f"
                " JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
                " WHERE p.station_id = ?"
                " AND f.status IN ('planned', 'uplifted', 'returned')",
                (station["id"],),
            )
            if live and int(live["n"]) > 0:
                raise ConflictError(f"station {code} still holds {live['n']} open flight(s)")
        change_status(
            db,
            actor,
            "maritime_airline_stations",
            "maritime_airline_station",
            "station",
            station,
            code,
            target,
            _STATION_TRANSITIONS,
        )
        return get_station(db, code)
    programme = get_blanket_programme(db, code)
    target_p = v.require_choice(status, PROGRAMME_STATUSES, "status")
    if target_p == "retired":
        live_p = db.query_one(
            "SELECT COUNT(*) AS n FROM maritime_flight_services"
            " WHERE programme_id = ?"
            " AND status IN ('planned', 'uplifted', 'returned')",
            (programme["id"],),
        )
        if live_p and int(live_p["n"]) > 0:
            raise ConflictError(
                f"blanket programme {code} still holds {live_p['n']} open flight(s)"
            )
    change_status(
        db,
        actor,
        "maritime_blanket_programmes",
        "maritime_blanket_programme",
        "blanket programme",
        programme,
        code,
        target_p,
        _PROGRAMME_TRANSITIONS,
    )
    return get_blanket_programme(db, code)


__all__ = [
    "PROGRAMME_SELECT",
    "PROGRAMME_STATUSES",
    "STATION_SELECT",
    "STATION_STATUSES",
    "add_blanket_programme",
    "add_station",
    "get_blanket_programme",
    "get_station",
    "require_active_station",
    "set_airline_status",
    "station_detail",
]
