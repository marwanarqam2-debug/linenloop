"""Occupancy forecast lifecycle: publish, cancel, revise.

Publishing is the commitment demand and staffing read, so it is
where overlap is refused and where a revision supersedes its
predecessor atomically. Kept apart from forecast drafting so the
commitment rules read as one small state machine.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.hospitality_common import move_status
from linenloop.occupancy import _TRANSITIONS, get_forecast
from linenloop.records import check_transition, ensure_new_code


def _publish_conflicts(db: Database, forecast: Row) -> list[Row]:
    """Published claims on the same room type/night from other forecasts."""
    return db.query(
        "SELECT other.code AS forecast_code, rt.code AS room_type_code,"
        " mine.stay_date FROM occupancy_forecast_lines mine"
        " JOIN occupancy_forecast_lines theirs"
        "   ON theirs.room_type_id = mine.room_type_id"
        "  AND theirs.stay_date = mine.stay_date AND theirs.forecast_id != mine.forecast_id"
        " JOIN occupancy_forecasts other ON other.id = theirs.forecast_id"
        "   AND other.status = 'published'"
        " JOIN room_types rt ON rt.id = mine.room_type_id"
        " WHERE mine.forecast_id = ? ORDER BY mine.stay_date, rt.code",
        (forecast["id"],),
    )


@mutation
def publish_forecast(db: Database, actor: str, code: str) -> Row:
    forecast = get_forecast(db, code)
    check_transition(str(forecast["status"]), "published", _TRANSITIONS, "forecast", code)
    if not forecast["lines"]:
        raise StateError(f"forecast {code} has no lines; nothing to publish")
    conflicts = _publish_conflicts(db, forecast)
    # A revision may overlap only the forecast it supersedes.
    blocking = [row for row in conflicts if row["forecast_code"] != forecast["supersedes_code"]]
    if blocking:
        first = blocking[0]
        raise ConflictError(
            f"forecast {code} overlaps published {first['forecast_code']} on"
            f" {first['room_type_code']} {first['stay_date']}"
            f" ({len(blocking)} overlapping room-night(s))"
        )
    if forecast["supersedes_id"] is not None:
        old = db.query_one(
            "SELECT * FROM occupancy_forecasts WHERE id = ?", (forecast["supersedes_id"],)
        )
        if old is not None and old["status"] == "published":
            move_status(
                db,
                actor,
                "occupancy_forecasts",
                "occupancy_forecast",
                old,
                str(forecast["supersedes_code"]),
                "superseded",
                _TRANSITIONS,
            )
    move_status(
        db,
        actor,
        "occupancy_forecasts",
        "occupancy_forecast",
        forecast,
        code,
        "published",
        _TRANSITIONS,
        extra={"published_at": utc_now(), "published_by": actor},
    )
    return get_forecast(db, code)


@mutation
def cancel_forecast(db: Database, actor: str, code: str) -> Row:
    forecast = get_forecast(db, code)
    move_status(
        db,
        actor,
        "occupancy_forecasts",
        "occupancy_forecast",
        forecast,
        code,
        "cancelled",
        _TRANSITIONS,
    )
    return get_forecast(db, code)


@mutation
def revise_forecast(db: Database, actor: str, code: str, new_code: str) -> Row:
    """Copy a published forecast into a new draft that supersedes it."""
    forecast = get_forecast(db, code)
    if forecast["status"] != "published":
        raise StateError(f"forecast {code} is {forecast['status']}; only published revises")
    new_code = v.require_code(new_code, "new code")
    ensure_new_code(db, "occupancy_forecasts", new_code, "occupancy forecast")
    cursor = db.execute(
        "INSERT INTO occupancy_forecasts (code, customer_id, site_id, plant_id, name,"
        " period_start, period_end, source, confidence_bps, supersedes_id,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new_code,
            forecast["customer_id"],
            forecast["site_id"],
            forecast["plant_id"],
            forecast["name"],
            forecast["period_start"],
            forecast["period_end"],
            forecast["source"],
            forecast["confidence_bps"],
            forecast["id"],
            actor,
            utc_now(),
        ),
    )
    new_id = int(cursor.lastrowid or 0)
    for line in forecast["lines"]:
        db.execute(
            "INSERT INTO occupancy_forecast_lines (forecast_id, room_type_id, stay_date,"
            " occupied_rooms, arrivals, departures, guests, changeover_bps)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                new_id,
                line["room_type_id"],
                line["stay_date"],
                line["occupied_rooms"],
                line["arrivals"],
                line["departures"],
                line["guests"],
                line["changeover_bps"],
            ),
        )
    db.audit(
        actor,
        "occupancy_forecast.revise",
        "occupancy_forecast",
        new_id,
        {"code": new_code, "supersedes": code},
    )
    return get_forecast(db, new_code)
