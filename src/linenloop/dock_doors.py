"""Dock doors: the physical bays appointments are booked against.

A door belongs to one plant, faces one way (inbound, outbound or
bidirectional), keeps operating hours appointments must fit inside,
and caps the pallets and weight of a single booking. Detention --
a vehicle still on the door after its slot -- is priced per
started quarter hour in integer cents, declared on the door so the
charge is a published rate, not an after-the-fact invention. A
door in maintenance or closed takes no new bookings; closing is
terminal and refused while future appointments still point at it.
"""

from __future__ import annotations

from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

DOOR_KINDS = ("inbound", "outbound", "bidirectional")
DOOR_STATUSES = ("active", "maintenance", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("maintenance", "closed"),
    "maintenance": ("active", "closed"),
    "closed": (),
}

_SELECT = "SELECT d.*, p.code AS plant_code FROM dock_doors d JOIN plants p ON p.id = d.plant_id"


@mutation
def add_door(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    open_time: str,
    close_time: str,
    max_pallets: int,
    max_weight_grams: int,
    detention_cents_per_quarter: int,
) -> Row:
    code = v.require_code(code, "dock door code")
    plant = sc.plant_ref(db, plant_code)
    kind = v.require_choice(kind, DOOR_KINDS, "door kind")
    opens = sc.time_minutes(open_time, "open time")
    closes = sc.time_minutes(close_time, "close time")
    if closes <= opens:
        raise ConflictError(
            f"dock door {code} closes at {close_time} before it opens at {open_time};"
            " overnight doors are not supported"
        )
    ensure_new_code(db, "dock_doors", code, "dock door")
    cursor = db.execute(
        "INSERT INTO dock_doors (code, plant_id, name, kind, open_time, close_time,"
        " max_pallets, max_weight_grams, detention_cents_per_quarter, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant["id"],
            v.require_text(name, "name"),
            kind,
            v.require_time(open_time, "open time"),
            v.require_time(close_time, "close time"),
            sc.require_quantity(max_pallets, "max pallets", 1, 1000),
            sc.require_quantity(max_weight_grams, "max weight grams", 1, 100_000_000),
            sc.require_cents(detention_cents_per_quarter, "detention cents per quarter"),
            utc_now(),
        ),
    )
    db.audit(actor, "dock_door.add", "dock_door", int(cursor.lastrowid or 0), {"code": code})
    return get_door(db, code)


def get_door(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE d.code = ?", code, "dock door", "dock door code")


def list_doors(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, DOOR_STATUSES)
    if plant_code is not None:
        sc.plant_ref(db, plant_code, active=False)
    return list_select(db, _SELECT, "d.code", limit, ("p.code", plant_code), ("d.status", status))


def require_bookable_door(db: Database, code: str, direction: str) -> Row:
    """An active door facing the way the appointment needs."""
    door = get_door(db, code)
    if door["status"] != "active":
        raise ConflictError(f"dock door {code} is {door['status']}; it takes no bookings")
    if door["kind"] not in (direction, "bidirectional"):
        raise ConflictError(
            f"dock door {code} is {door['kind']}; a {direction} appointment cannot use it"
        )
    return door


@mutation
def set_door_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, DOOR_STATUSES, "status")
    door = get_door(db, code)
    check_transition(str(door["status"]), status, _TRANSITIONS, "dock door", code)
    if status != "active":
        open_rows = db.query_one(
            "SELECT COUNT(*) AS n FROM dock_appointments WHERE door_id = ?"
            " AND status IN ('requested', 'confirmed', 'checked_in', 'unloading')",
            (door["id"],),
        )
        if open_rows and int(open_rows["n"]) > 0:
            raise ConflictError(
                f"dock door {code} still has {open_rows['n']} open appointment(s);"
                " complete or cancel them first"
            )
        lanes = db.query_one(
            "SELECT COUNT(*) AS n FROM crossdock_lanes WHERE status = 'active'"
            " AND (inbound_door_id = ? OR outbound_door_id = ?)",
            (door["id"], door["id"]),
        )
        if lanes and int(lanes["n"]) > 0:
            raise ConflictError(f"dock door {code} serves {lanes['n']} active cross-dock lane(s)")
    record_status_change(db, actor, "dock_doors", "dock_door", code, door, status)
    return get_door(db, code)
