"""Meters and cumulative readings: the measured facts.

Split out of :mod:`linenloop.telemetry` (round CA), which keeps
utility rates and batch cost allocation. Quantities are integer
milli-units (milli-kWh, milli-litres) so meter arithmetic never
floats; readings are cumulative and must not go backwards, and
consumption is the delta. telemetry imports these primitives and
re-exports the public names, so existing import paths are unchanged.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.records import ensure_new_code, fetch_by_code, list_select

__all__ = [
    "KIND_UNITS",
    "METER_KINDS",
    "add_meter",
    "consumption",
    "get_meter",
    "list_meters",
    "record_reading",
]

METER_KINDS = ("energy", "water", "gas", "chemical", "steam")
KIND_UNITS = {
    "energy": "kWh",
    "water": "litre",
    "gas": "kWh",
    "chemical": "ml",
    "steam": "kg",
}

_SELECT = (
    "SELECT m.*, p.code AS plant_code, mc.code AS machine_code FROM meters m"
    " LEFT JOIN plants p ON p.id = m.plant_id"
    " LEFT JOIN machines mc ON mc.id = m.machine_id"
)


@mutation
def add_meter(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    plant_code: str | None = None,
    machine_code: str | None = None,
) -> Row:
    code = v.require_code(code, "meter code")
    ensure_new_code(db, "meters", code, "meter code")
    kind = v.require_choice(kind, METER_KINDS, "meter kind")
    plant_id = int(get_plant(db, plant_code)["id"]) if plant_code else None
    machine_id = None
    if machine_code:
        machine = get_machine(db, machine_code)
        machine_id = int(machine["id"])
        if plant_id is None:
            plant_id = int(machine["plant_id"])
        elif int(machine["plant_id"]) != plant_id:
            raise ConflictError(f"machine {machine_code} is not at plant {plant_code}")
    if plant_id is None:
        raise ConflictError("a meter belongs to a plant or a machine")
    cursor = db.execute(
        "INSERT INTO meters (code, plant_id, machine_id, kind, unit, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (code, plant_id, machine_id, kind, KIND_UNITS[kind], utc_now()),
    )
    db.audit(actor, "meter.add", "meter", cursor.lastrowid, {"kind": kind})
    return get_meter(db, code)


def get_meter(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE m.code = ?", code, "meter", "meter code")


def list_meters(
    db: Database, plant_code: str | None = None, kind: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if kind is not None:
        kind = v.require_choice(kind, METER_KINDS, "meter kind")
    return list_select(db, _SELECT, "m.code", limit, ("p.code", plant_code), ("m.kind", kind))


@mutation
def record_reading(
    db: Database,
    actor: str,
    meter_code: str,
    read_at: str,
    cumulative_milli: int,
    note: str = "",
) -> Row:
    meter = get_meter(db, meter_code)
    v.require_int(cumulative_milli, "cumulative reading (milli)", 0, 10**15)
    stamp = v.parse_moment(read_at, "read at").isoformat()
    previous = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at < ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], stamp),
    )
    if previous and cumulative_milli < int(previous["cumulative_milli"]):
        raise ConflictError(
            f"meter {meter_code} reading {cumulative_milli} goes backwards from"
            f" {previous['cumulative_milli']} at {previous['read_at']};"
            " record a meter replacement instead"
        )
    following = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at > ? ORDER BY read_at LIMIT 1",
        (meter["id"], stamp),
    )
    if following and cumulative_milli > int(following["cumulative_milli"]):
        raise ConflictError(
            f"meter {meter_code} reading {cumulative_milli} exceeds the later"
            f" {following['cumulative_milli']} at {following['read_at']}"
        )
    cursor = db.execute(
        "INSERT INTO meter_readings (meter_id, read_at, cumulative_milli, actor, note, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (
            meter["id"],
            stamp,
            cumulative_milli,
            actor,
            v.optional_text(note, "note", 200),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "meter.reading",
        "meter",
        int(meter["id"]),
        {"read_at": stamp, "cumulative_milli": cumulative_milli},
    )
    return {
        "id": cursor.lastrowid,
        "meter_code": meter_code,
        "read_at": stamp,
        "cumulative_milli": cumulative_milli,
        "unit": meter["unit"],
    }


def consumption(db: Database, meter_code: str, start: str, end: str) -> Row:
    """Metered delta between the readings bracketing a window."""
    meter = get_meter(db, meter_code)
    start = v.parse_moment(start, "window start").isoformat()
    end = v.parse_moment(end, "window end").isoformat()
    opening = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at <= ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], start),
    )
    closing = db.query_one(
        "SELECT cumulative_milli, read_at FROM meter_readings WHERE meter_id = ?"
        " AND read_at <= ? ORDER BY read_at DESC LIMIT 1",
        (meter["id"], end),
    )
    if opening is None or closing is None or opening["read_at"] == closing["read_at"]:
        raise NotFoundError(f"meter {meter_code} lacks readings bracketing {start}..{end}")
    delta = int(closing["cumulative_milli"]) - int(opening["cumulative_milli"])
    return {
        "meter_code": meter_code,
        "kind": meter["kind"],
        "unit": meter["unit"],
        "opening_milli": opening["cumulative_milli"],
        "closing_milli": closing["cumulative_milli"],
        "consumption_milli": delta,
        "consumption_units": delta / 1000,
    }
