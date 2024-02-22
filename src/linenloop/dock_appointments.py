"""Dock appointments: booked slots on a door, with capacity rules.

Requested appointments are tentative; confirming re-checks every
capacity rule (door overlap, vehicle double-booking, supplier
window, door caps) inside the transaction. Booking checks the
same rules against reserving appointments so hopeless requests
fail at the counter.
"""

from __future__ import annotations

from datetime import datetime

from linenloop import delivery_windows, dock_doors
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import ensure_new_code, fetch_by_code

DIRECTIONS = ("inbound", "outbound")
SOURCE_KINDS = (
    "supplier_delivery",
    "customer_collection",
    "carrier_delivery",
    "transfer_inbound",
    "route_dispatch",
)
APPOINTMENT_STATUSES = (
    "requested",
    "confirmed",
    "checked_in",
    "unloading",
    "completed",
    "no_show",
    "cancelled",
)
RESERVING = ("confirmed", "checked_in", "unloading")

_SELECT = (
    "SELECT a.*, d.code AS door_code, p.code AS plant_code,"
    " s.code AS supplier_code, cu.code AS customer_code,"
    " ca.code AS carrier_code, ve.code AS vehicle_code,"
    " po.code AS purchase_order_code, tr.code AS transfer_code,"
    " ro.code AS route_code"
    " FROM dock_appointments a"
    " JOIN dock_doors d ON d.id = a.door_id"
    " JOIN plants p ON p.id = d.plant_id"
    " LEFT JOIN suppliers s ON s.id = a.supplier_id"
    " LEFT JOIN customers cu ON cu.id = a.customer_id"
    " LEFT JOIN carriers ca ON ca.id = a.carrier_id"
    " LEFT JOIN vehicles ve ON ve.id = a.vehicle_id"
    " LEFT JOIN purchase_orders po ON po.id = a.purchase_order_id"
    " LEFT JOIN transfers tr ON tr.id = a.transfer_id"
    " LEFT JOIN routes ro ON ro.id = a.route_id"
)


def get_appointment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_SELECT} WHERE a.code = ?", code, "dock appointment", "appointment code"
    )


def list_appointments(
    db: Database,
    door_code: str | None = None,
    plant_code: str | None = None,
    status: str | None = None,
    on_date: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, APPOINTMENT_STATUSES)
    if door_code is not None:
        dock_doors.get_door(db, door_code)
    if plant_code is not None:
        sc.plant_ref(db, plant_code, active=False)
    day = v.parse_date(on_date, "date").isoformat() if on_date is not None else None
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR d.code = ?) AND (? IS NULL OR p.code = ?)"
        " AND (? IS NULL OR a.status = ?)"
        " AND (? IS NULL OR substr(a.scheduled_start, 1, 10) = ?)"
        " ORDER BY a.scheduled_start, a.code LIMIT ?",
        (door_code, door_code, plant_code, plant_code, status, status, day, day, limit),
    )


def _check_interval(door: Row, start: datetime, end: datetime) -> None:
    if end <= start:
        raise ConflictError("appointment end must be after its start")
    minutes = sc.minutes_between(start, end)
    if minutes < 15 or minutes > 480:
        raise ConflictError(f"appointment lasts {minutes} minutes; book 15 to 480")
    if start.date() != end.date():
        raise ConflictError("an appointment must start and end on the same day")
    opens = sc.time_minutes(str(door["open_time"]), "open time")
    closes = sc.time_minutes(str(door["close_time"]), "close time")
    if start.hour * 60 + start.minute < opens or end.hour * 60 + end.minute > closes:
        raise ConflictError(
            f"dock door {door['code']} operates {door['open_time']} to"
            f" {door['close_time']}; the appointment falls outside"
        )


def _check_capacity(
    db: Database,
    door: Row,
    start: datetime,
    end: datetime,
    pallets: int,
    weight_grams: int,
    vehicle_id: int | None,
    supplier_id: int | None,
    exclude_id: int | None,
) -> None:
    if pallets > int(door["max_pallets"]):
        raise ConflictError(
            f"{pallets} pallets exceed dock door {door['code']} capacity {door['max_pallets']}"
        )
    if weight_grams > int(door["max_weight_grams"]):
        raise ConflictError(
            f"{weight_grams} grams exceed dock door {door['code']} capacity"
            f" {door['max_weight_grams']}"
        )
    clash = db.query_one(
        "SELECT code FROM dock_appointments WHERE door_id = ?"
        " AND status IN ('confirmed', 'checked_in', 'unloading')"
        " AND scheduled_start < ? AND scheduled_end > ?"
        " AND (? IS NULL OR id != ?) ORDER BY scheduled_start LIMIT 1",
        (
            door["id"],
            sc.format_moment(end),
            sc.format_moment(start),
            exclude_id,
            exclude_id,
        ),
    )
    if clash is not None:
        raise ConflictError(f"dock door {door['code']} is already reserved by {clash['code']} then")
    if vehicle_id is not None:
        busy = db.query_one(
            "SELECT code FROM dock_appointments WHERE vehicle_id = ?"
            " AND status IN ('confirmed', 'checked_in', 'unloading')"
            " AND scheduled_start < ? AND scheduled_end > ?"
            " AND (? IS NULL OR id != ?) ORDER BY scheduled_start LIMIT 1",
            (
                vehicle_id,
                sc.format_moment(end),
                sc.format_moment(start),
                exclude_id,
                exclude_id,
            ),
        )
        if busy is not None:
            raise ConflictError(f"vehicle is already booked on appointment {busy['code']} then")
    if supplier_id is not None:
        window = delivery_windows.matching_window(
            db, supplier_id, int(door["plant_id"]), start, end
        )
        if window is not None:
            day = start.date().isoformat()
            used = db.query_one(
                "SELECT COALESCE(SUM(pallets), 0) AS n FROM dock_appointments"
                " WHERE supplier_id = ? AND status IN"
                " ('confirmed', 'checked_in', 'unloading', 'completed')"
                " AND substr(scheduled_start, 1, 10) = ?"
                " AND (? IS NULL OR id != ?)",
                (supplier_id, day, exclude_id, exclude_id),
            )
            already = int(used["n"]) if used else 0
            if already + pallets > int(window["max_pallets"]):
                raise ConflictError(
                    f"window {window['code']} allows {window['max_pallets']} pallets"
                    f" that day; {already} are booked and this adds {pallets}"
                )


def check_booking(db: Database, appointment: Row, start: datetime, end: datetime) -> None:
    """Re-run every capacity rule for a stored appointment (confirm/reschedule)."""
    door = dock_doors.require_bookable_door(
        db, str(appointment["door_code"]), str(appointment["direction"])
    )
    _check_interval(door, start, end)
    _check_capacity(
        db,
        door,
        start,
        end,
        int(appointment["pallets"]),
        int(appointment["weight_grams"]),
        int(appointment["vehicle_id"]) if appointment["vehicle_id"] else None,
        int(appointment["supplier_id"]) if appointment["supplier_id"] else None,
        int(appointment["id"]),
    )


@mutation
def book_appointment(
    db: Database,
    actor: str,
    code: str,
    door_code: str,
    direction: str,
    source_kind: str,
    scheduled_start: str,
    scheduled_end: str,
    pallets: int,
    pieces: int,
    weight_grams: int,
    supplier_code: str | None = None,
    customer_code: str | None = None,
    carrier_code: str | None = None,
    vehicle_code: str | None = None,
    purchase_order_code: str | None = None,
    transfer_code: str | None = None,
    route_code: str | None = None,
    vehicle_registration: str = "",
) -> Row:
    code = v.require_code(code, "appointment code")
    direction = v.require_choice(direction, DIRECTIONS, "direction")
    source_kind = v.require_choice(source_kind, SOURCE_KINDS, "source kind")
    if direction == "outbound" and source_kind != "route_dispatch":
        raise ConflictError("an outbound appointment is a route dispatch")
    if direction == "inbound" and source_kind == "route_dispatch":
        raise ConflictError("a route dispatch is an outbound appointment")
    door = dock_doors.require_bookable_door(db, door_code, direction)
    start = sc.parse_moment(scheduled_start, "scheduled start")
    end = sc.parse_moment(scheduled_end, "scheduled end")
    _check_interval(door, start, end)
    pallets = sc.require_quantity(pallets, "pallets", 1, 1000)
    pieces = sc.require_quantity(pieces, "pieces", 0, 1_000_000)
    weight_grams = sc.require_quantity(weight_grams, "weight grams", 0, 100_000_000)

    supplier = sc.supplier_ref(db, supplier_code) if supplier_code else None
    customer = sc.customer_ref(db, customer_code) if customer_code else None
    carrier = sc.carrier_ref(db, carrier_code) if carrier_code else None
    vehicle = sc.vehicle_ref(db, vehicle_code) if vehicle_code else None
    if carrier is not None and vehicle is not None:
        raise ConflictError(
            "name a carrier or an own vehicle, not both; a carrier's vehicle"
            " goes in vehicle_registration"
        )
    order = sc.purchase_order_ref(db, purchase_order_code) if purchase_order_code else None
    transfer = sc.transfer_ref(db, transfer_code) if transfer_code else None
    route = sc.route_ref(db, route_code) if route_code else None

    required_ref = {
        "supplier_delivery": ("supplier", supplier),
        "customer_collection": ("customer", customer),
        "carrier_delivery": ("carrier", carrier),
        "transfer_inbound": ("transfer", transfer),
        "route_dispatch": ("route", route),
    }[source_kind]
    if required_ref[1] is None:
        raise ConflictError(f"a {source_kind} appointment needs a {required_ref[0]}")
    if order is not None:
        if source_kind != "supplier_delivery" or supplier is None:
            raise ConflictError("a purchase order belongs on a supplier delivery")
        if int(order["supplier_id"]) != int(supplier["id"]):
            raise ConflictError(
                f"purchase order {purchase_order_code} is not from supplier {supplier_code}"
            )
        if order["plant_id"] is None or int(order["plant_id"]) != int(door["plant_id"]):
            raise ConflictError(
                f"purchase order {purchase_order_code} is not for plant {door['plant_code']}"
            )
        if order["status"] not in ("sent", "partially_received"):
            raise ConflictError(
                f"purchase order {purchase_order_code} is {order['status']};"
                " dock slots book against sent orders"
            )
    if transfer is not None:
        if int(transfer["to_plant_id"]) != int(door["plant_id"]):
            raise ConflictError(
                f"transfer {transfer_code} is not inbound to plant {door['plant_code']}"
            )
        if transfer["status"] not in ("planned", "in_transit", "partially_received"):
            raise ConflictError(f"transfer {transfer_code} is {transfer['status']}")
    if route is not None:
        if route["status"] not in ("planned", "dispatched"):
            raise ConflictError(f"route {route_code} is {route['status']}")
        if str(route["scheduled_on"]) != start.date().isoformat():
            raise ConflictError(
                f"route {route_code} runs {route['scheduled_on']}, not {start.date().isoformat()}"
            )
        if vehicle is not None and int(route["vehicle_id"]) != int(vehicle["id"]):
            raise ConflictError(f"route {route_code} runs a different vehicle")
    _check_capacity(
        db,
        door,
        start,
        end,
        pallets,
        weight_grams,
        sc.optional_ref_id(vehicle),
        sc.optional_ref_id(supplier),
        None,
    )
    ensure_new_code(db, "dock_appointments", code, "dock appointment")
    cursor = db.execute(
        "INSERT INTO dock_appointments (code, door_id, direction, source_kind,"
        " supplier_id, customer_id, carrier_id, vehicle_id, purchase_order_id,"
        " transfer_id, route_id, vehicle_registration, scheduled_start,"
        " scheduled_end, pallets, pieces, weight_grams, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            door["id"],
            direction,
            source_kind,
            sc.optional_ref_id(supplier),
            sc.optional_ref_id(customer),
            sc.optional_ref_id(carrier),
            sc.optional_ref_id(vehicle),
            sc.optional_ref_id(order),
            sc.optional_ref_id(transfer),
            sc.optional_ref_id(route),
            v.optional_text(vehicle_registration, "vehicle registration", 50),
            sc.format_moment(start),
            sc.format_moment(end),
            pallets,
            pieces,
            weight_grams,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "dock_appointment.book",
        "dock_appointment",
        int(cursor.lastrowid or 0),
        {"code": code, "door": door_code},
    )
    return get_appointment(db, code)
