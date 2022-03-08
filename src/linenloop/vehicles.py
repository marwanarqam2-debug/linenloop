"""Vehicles: the vans that run delivery routes.

Capacity is tracked in both grams and pieces because linen is bulky
before it is heavy: a van can cube out on duvet covers long before it
weighs out. Route planning checks both. A vehicle in maintenance or
retired cannot take a new route; retiring is terminal.
"""

from __future__ import annotations

from linenloop.db import Database, Row, require_actor, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError
from linenloop.validation import (
    optional_text,
    require_choice,
    require_code,
    require_int,
    require_text,
)

VEHICLE_STATUSES = ("active", "maintenance", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}


def add_vehicle(
    db: Database,
    actor: str,
    code: str,
    name: str,
    capacity_grams: int,
    capacity_pieces: int,
    registration: str = "",
) -> Row:
    actor = require_actor(actor)
    code = require_code(code, "vehicle code")
    require_int(capacity_grams, "capacity grams", 1, 100000000)
    require_int(capacity_pieces, "capacity pieces", 1, 1000000)
    with db.write():
        if db.query_one("SELECT id FROM vehicles WHERE code = ?", (code,)):
            raise ConflictError(f"vehicle code already exists: {code}")
        cursor = db.execute(
            "INSERT INTO vehicles (code, name, registration, capacity_grams,"
            " capacity_pieces, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                require_text(name, "name"),
                optional_text(registration, "registration", 50),
                capacity_grams,
                capacity_pieces,
                utc_now(),
            ),
        )
        vehicle_id = int(cursor.lastrowid or 0)
        db.audit(actor, "vehicle.add", "vehicle", vehicle_id, {"code": code})
    return get_vehicle(db, code)


def get_vehicle(db: Database, code: str) -> Row:
    row = db.query_one(
        "SELECT * FROM vehicles WHERE code = ?", (require_code(code, "vehicle code"),)
    )
    if row is None:
        raise NotFoundError(f"no such vehicle: {code}")
    return row


def list_vehicles(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = require_choice(status, VEHICLE_STATUSES, "status")
    return db.query(
        "SELECT * FROM vehicles WHERE (? IS NULL OR status = ?) ORDER BY code LIMIT ?",
        (status, status, limit),
    )


def set_vehicle_status(db: Database, actor: str, code: str, status: str) -> Row:
    actor = require_actor(actor)
    status = require_choice(status, VEHICLE_STATUSES, "status")
    with db.write():
        vehicle = get_vehicle(db, code)
        current = str(vehicle["status"])
        if status not in _TRANSITIONS[current]:
            raise StateError(f"vehicle {code} cannot move from {current} to {status}")
        if status != "active":
            open_routes = db.query_one(
                "SELECT COUNT(*) AS n FROM routes WHERE vehicle_id = ?"
                " AND status IN ('planned', 'dispatched')",
                (vehicle["id"],),
            )
            if open_routes and int(open_routes["n"]) > 0:
                raise ConflictError(
                    f"vehicle {code} has {open_routes['n']} open route(s);"
                    " finish or cancel them first"
                )
        db.execute("UPDATE vehicles SET status = ? WHERE id = ?", (status, vehicle["id"]))
        db.audit(
            actor,
            "vehicle.status",
            "vehicle",
            int(vehicle["id"]),
            {"from": current, "to": status},
        )
    return get_vehicle(db, code)


def require_active_vehicle(db: Database, code: str) -> Row:
    vehicle = get_vehicle(db, code)
    if vehicle["status"] != "active":
        raise StateError(f"vehicle {code} is {vehicle['status']}")
    return vehicle
