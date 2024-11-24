"""Flight blanket services: uplift, return and loss per flight.

A flight service uplifts a counted number of blankets under a
programme and later counts what returns: the difference is loss
(charged at the programme's loss rate) or surplus returned from
earlier flights, named and never netted silently against another
flight's loss. Station capacity is reserved by planned flights, so
the day's uplift cannot be promised twice. The grouped airline
list (stations, programmes or flights) lives here beside the
flight entity it mostly reads.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.maritime_airline import (
    PROGRAMME_SELECT,
    PROGRAMME_STATUSES,
    STATION_SELECT,
    STATION_STATUSES,
    get_blanket_programme,
    get_station,
    require_active_station,
    station_detail,
)
from linenloop.maritime_common import (
    audit,
    change_status,
    create_row,
    get_row,
    list_rows,
    moment_text,
    require_count,
    stamp,
)

_FLIGHT_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.airline, p.blanket_kind,"
    " s.code AS station_code FROM maritime_flight_services x"
    " JOIN maritime_blanket_programmes p ON p.id = x.programme_id"
    " JOIN maritime_airline_stations s ON s.id = p.station_id"
)
FLIGHT_STATUSES = ("planned", "uplifted", "returned", "closed", "cancelled")
_FLIGHT_TRANSITIONS = {
    "planned": ("uplifted", "cancelled"),
    "uplifted": ("returned", "cancelled"),
    "returned": ("closed",),
    "closed": (),
    "cancelled": (),
}


@mutation
def add_flight_service(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    flight_number: str,
    service_date: str,
    departs_at: str,
    uplift_count: int | None = None,
) -> Row:
    """Plan one flight's uplift, reserving station capacity for the day."""
    code = v.require_code(code, "flight service code")
    programme = get_blanket_programme(db, programme_code)
    if programme["status"] != "active":
        raise StateError(f"blanket programme {programme_code} is retired")
    station = require_active_station(db, str(programme["station_code"]))
    day = v.parse_date(service_date, "service date")
    departs = v.parse_moment(departs_at, "departs at")
    if departs.date() != day:
        raise ValidationError(
            f"departs at {departs_at} does not fall on service date {service_date}"
        )
    uplift = (
        int(programme["uplift_per_flight"])
        if uplift_count is None
        else require_count(uplift_count, "uplift count", 1)
    )
    if uplift > int(programme["par_count"]):
        raise ValidationError(
            f"uplift count ({uplift}) exceeds programme par ({programme['par_count']})"
        )
    reserved = db.query_one(
        "SELECT COALESCE(SUM(f.uplift_count), 0) AS reserved"
        " FROM maritime_flight_services f"
        " JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        " WHERE p.station_id = ? AND f.service_date = ?"
        " AND f.status IN ('planned', 'uplifted', 'returned', 'closed')",
        (station["id"], day.isoformat()),
    )
    already = int(reserved["reserved"]) if reserved else 0
    capacity = int(station["daily_capacity_pieces"])
    if already + uplift > capacity:
        raise ConflictError(
            f"station {station['code']} capacity {capacity} pieces on "
            f"{day.isoformat()} already reserves {already}; "
            f"uplift of {uplift} does not fit"
        )
    create_row(
        db,
        actor,
        "maritime_flight_services",
        "maritime_flight_service",
        "flight service",
        {
            "code": code,
            "programme_id": programme["id"],
            "flight_number": v.require_text(flight_number, "flight number", 32),
            "service_date": day.isoformat(),
            "departs_at": moment_text(departs),
            "uplift_count": uplift,
            "return_count": 0,
            "loss_count": 0,
            "surplus_count": 0,
            "charge_cents": 0,
            "status": "planned",
            "created_by": actor,
            "created_at": stamp(),
            "closed_by": "",
            "closed_on": "",
        },
        {"code": code, "programme": programme_code, "uplift_count": uplift},
    )
    return get_flight_service(db, code)


def get_flight_service(db: Database, code: str) -> Row:
    return get_row(db, _FLIGHT_SELECT, code, "flight service")


def list_airline(
    db: Database,
    kind: str | None = None,
    code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> Row | list[Row]:
    """Stations, blanket programmes or flight services, by ``kind``."""
    chosen = v.require_choice(kind or "flight", ("station", "programme", "flight"), "kind")
    if chosen == "station":
        if code:
            return station_detail(db, code)
        cleaned = v.check_listing(limit, status, STATION_STATUSES)
        return list_rows(db, STATION_SELECT, "x.code", limit, ("x.status", cleaned))
    if chosen == "programme":
        if code:
            return get_blanket_programme(db, code)
        cleaned_p = v.check_listing(limit, status, PROGRAMME_STATUSES)
        return list_rows(db, PROGRAMME_SELECT, "x.code", limit, ("x.status", cleaned_p))
    if code:
        return get_flight_service(db, code)
    cleaned_f = v.check_listing(limit, status, FLIGHT_STATUSES)
    return list_rows(db, _FLIGHT_SELECT, "x.service_date, x.code", limit, ("x.status", cleaned_f))


@mutation
def advance_flight(
    db: Database,
    actor: str,
    code: str,
    status: str,
    return_count: int | None = None,
    on: str | None = None,
) -> Row:
    """Uplift, record returns, close (charging loss) or cancel a flight."""
    flight = get_flight_service(db, code)
    target = v.require_choice(status, FLIGHT_STATUSES, "status")
    if target == "returned":
        if return_count is None:
            raise ValidationError("recording returns needs --return-count")
        returned = require_count(return_count, "return count")
        programme = get_blanket_programme(db, str(flight["programme_code"]))
        ceiling = int(flight["uplift_count"]) + int(programme["par_count"])
        if returned > ceiling:
            raise ValidationError(f"return count ({returned}) exceeds uplift plus par ({ceiling})")
        loss = max(int(flight["uplift_count"]) - returned, 0)
        surplus = max(returned - int(flight["uplift_count"]), 0)
        change_status(
            db,
            actor,
            "maritime_flight_services",
            "maritime_flight_service",
            "flight service",
            flight,
            code,
            target,
            _FLIGHT_TRANSITIONS,
        )
        db.execute(
            "UPDATE maritime_flight_services SET return_count = ?,"
            " loss_count = ?, surplus_count = ? WHERE id = ?",
            (returned, loss, surplus, flight["id"]),
        )
        audit(
            db,
            actor,
            "maritime_flight_service.return",
            "maritime_flight_service",
            int(flight["id"]),
            {"code": code, "return_count": returned, "loss_count": loss, "surplus_count": surplus},
        )
        return get_flight_service(db, code)
    if return_count is not None:
        raise ValidationError("return count is recorded when the flight returns")
    change_status(
        db,
        actor,
        "maritime_flight_services",
        "maritime_flight_service",
        "flight service",
        flight,
        code,
        target,
        _FLIGHT_TRANSITIONS,
    )
    if target == "closed":
        if not on:
            raise ValidationError("closing a flight needs --on (the close date)")
        closed_on = v.parse_date(on, "closed on")
        if closed_on.isoformat() < str(flight["service_date"]):
            raise ValidationError("closed on must not precede the service date")
        programme = get_blanket_programme(db, str(flight["programme_code"]))
        charge = int(flight["uplift_count"]) * int(programme["unit_price_cents"]) + int(
            flight["loss_count"]
        ) * int(programme["loss_charge_cents"])
        db.execute(
            "UPDATE maritime_flight_services SET charge_cents = ?,"
            " closed_by = ?, closed_on = ? WHERE id = ?",
            (charge, actor, closed_on.isoformat(), flight["id"]),
        )
        audit(
            db,
            actor,
            "maritime_flight_service.close",
            "maritime_flight_service",
            int(flight["id"]),
            {"code": code, "loss_count": flight["loss_count"], "charge_cents": charge},
        )
    return get_flight_service(db, code)


def station_day(db: Database, station_code: str, on: str) -> dict[str, object]:
    """One station day: reserved uplift against stated capacity."""
    station = get_station(db, station_code)
    day = v.parse_date(on, "station date").isoformat()
    row = db.query_one(
        "SELECT COUNT(*) AS flights,"
        " COALESCE(SUM(f.uplift_count), 0) AS uplift_count,"
        " COALESCE(SUM(f.return_count), 0) AS return_count,"
        " COALESCE(SUM(f.loss_count), 0) AS loss_count"
        " FROM maritime_flight_services f"
        " JOIN maritime_blanket_programmes p ON p.id = f.programme_id"
        " WHERE p.station_id = ? AND f.service_date = ?"
        " AND f.status <> 'cancelled'",
        (station["id"], day),
    )
    capacity = int(station["daily_capacity_pieces"])
    uplift = int(row["uplift_count"]) if row else 0
    return {
        "station_code": station_code,
        "on": day,
        "capacity_pieces": capacity,
        "uplift_count": uplift,
        "headroom_pieces": capacity - uplift,
        "flights": int(row["flights"]) if row else 0,
        "return_count": int(row["return_count"]) if row else 0,
        "loss_count": int(row["loss_count"]) if row else 0,
        "over_capacity": uplift > capacity,
    }


__all__ = [
    "FLIGHT_STATUSES",
    "add_flight_service",
    "advance_flight",
    "get_flight_service",
    "list_airline",
    "station_day",
]
