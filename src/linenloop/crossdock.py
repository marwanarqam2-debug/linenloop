"""Cross-dock lanes and shipments: inbound-to-outbound flow-through.

A lane pairs inbound/outbound doors at one plant, caps pallets on
the lane and declares a target dwell. A shipment has exactly one
source and one destination and moves expected -> received ->
sorting -> staged -> loading -> departed, with hold/release.
"""

from __future__ import annotations

from linenloop import dock_appointments, dock_doors
from linenloop import supply_common as sc
from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    record_status_change,
)

LANE_STATUSES = ("active", "paused", "closed")
_LANE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("paused", "closed"),
    "paused": ("active", "closed"),
    "closed": (),
}
SOURCE_KINDS = ("supplier", "customer", "transfer", "appointment")
DESTINATION_KINDS = ("customer", "plant", "route")
SHIPMENT_STATUSES = (
    "expected",
    "received",
    "sorting",
    "staged",
    "loading",
    "departed",
    "held",
    "cancelled",
)
ON_LANE = ("received", "sorting", "staged", "loading", "held")

_LANE_SELECT = (
    "SELECT l.*, p.code AS plant_code, di.code AS inbound_door_code,"
    " do.code AS outbound_door_code FROM crossdock_lanes l"
    " JOIN plants p ON p.id = l.plant_id"
    " JOIN dock_doors di ON di.id = l.inbound_door_id"
    " JOIN dock_doors do ON do.id = l.outbound_door_id"
)
_SHIPMENT_SELECT = (
    "SELECT sh.*, l.code AS lane_code, p.code AS plant_code,"
    " s.code AS supplier_code, cu.code AS customer_code,"
    " tr.code AS transfer_code, ap.code AS appointment_code,"
    " dc.code AS destination_customer_code, dp.code AS destination_plant_code,"
    " ro.code AS route_code,"
    " COALESCE((SELECT SUM(quantity_expected) FROM crossdock_lines"
    "   WHERE shipment_id = sh.id), 0) AS pieces_expected,"
    " COALESCE((SELECT SUM(quantity_sorted) FROM crossdock_lines"
    "   WHERE shipment_id = sh.id), 0) AS pieces_sorted,"
    " COALESCE((SELECT SUM(quantity_loaded) FROM crossdock_lines"
    "   WHERE shipment_id = sh.id), 0) AS pieces_loaded,"
    " COALESCE((SELECT SUM(quantity_damaged) FROM crossdock_lines"
    "   WHERE shipment_id = sh.id), 0) AS pieces_damaged"
    " FROM crossdock_shipments sh"
    " JOIN crossdock_lanes l ON l.id = sh.lane_id"
    " JOIN plants p ON p.id = l.plant_id"
    " LEFT JOIN suppliers s ON s.id = sh.supplier_id"
    " LEFT JOIN customers cu ON cu.id = sh.customer_id"
    " LEFT JOIN transfers tr ON tr.id = sh.transfer_id"
    " LEFT JOIN dock_appointments ap ON ap.id = sh.appointment_id"
    " LEFT JOIN customers dc ON dc.id = sh.destination_customer_id"
    " LEFT JOIN plants dp ON dp.id = sh.destination_plant_id"
    " LEFT JOIN routes ro ON ro.id = sh.route_id"
)


@mutation
def add_lane(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    inbound_door_code: str,
    outbound_door_code: str,
    max_pallets: int,
    target_dwell_minutes: int,
) -> Row:
    code = v.require_code(code, "cross-dock lane code")
    plant = sc.plant_ref(db, plant_code)
    inbound = dock_doors.require_bookable_door(db, inbound_door_code, "inbound")
    outbound = dock_doors.require_bookable_door(db, outbound_door_code, "outbound")
    if inbound["id"] == outbound["id"]:
        raise ConflictError("a cross-dock lane needs distinct inbound and outbound doors")
    for door in (inbound, outbound):
        if int(door["plant_id"]) != int(plant["id"]):
            raise ConflictError(f"dock door {door['code']} is not at plant {plant_code}")
    ensure_new_code(db, "crossdock_lanes", code, "cross-dock lane")
    cursor = db.execute(
        "INSERT INTO crossdock_lanes (code, plant_id, name, inbound_door_id,"
        " outbound_door_id, max_pallets, target_dwell_minutes, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plant["id"],
            v.require_text(name, "name"),
            inbound["id"],
            outbound["id"],
            sc.require_quantity(max_pallets, "max pallets", 1, 10000),
            sc.require_quantity(target_dwell_minutes, "target dwell minutes", 5, 10080),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "crossdock_lane.add",
        "crossdock_lane",
        int(cursor.lastrowid or 0),
        {"code": code},
    )
    return get_lane(db, code)


def get_lane(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_LANE_SELECT} WHERE l.code = ?", code, "cross-dock lane", "lane code"
    )


def list_lanes(
    db: Database,
    plant_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, LANE_STATUSES)
    if plant_code is not None:
        sc.plant_ref(db, plant_code, active=False)
    return list_select(
        db, _LANE_SELECT, "l.code", limit, ("p.code", plant_code), ("l.status", status)
    )


@mutation
def set_lane_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, LANE_STATUSES, "status")
    lane = get_lane(db, code)
    check_transition(str(lane["status"]), status, _LANE_TRANSITIONS, "cross-dock lane", code)
    if status != "active":
        open_rows = db.query_one(
            "SELECT COUNT(*) AS n FROM crossdock_shipments WHERE lane_id = ?"
            " AND status IN ('expected', 'received', 'sorting', 'staged', 'loading', 'held')",
            (lane["id"],),
        )
        if open_rows and int(open_rows["n"]) > 0:
            raise ConflictError(
                f"cross-dock lane {code} still carries {open_rows['n']} open shipment(s)"
            )
    record_status_change(db, actor, "crossdock_lanes", "crossdock_lane", code, lane, status)
    return get_lane(db, code)


def get_shipment(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        f"{_SHIPMENT_SELECT} WHERE sh.code = ?",
        code,
        "cross-dock shipment",
        "shipment code",
    )


def list_shipments(
    db: Database,
    lane_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, SHIPMENT_STATUSES)
    if lane_code is not None:
        get_lane(db, lane_code)
    return list_select(
        db,
        _SHIPMENT_SELECT,
        "sh.expected_at, sh.code",
        limit,
        ("l.code", lane_code),
        ("sh.status", status),
    )


@mutation
def create_shipment(
    db: Database,
    actor: str,
    code: str,
    lane_code: str,
    source_kind: str,
    destination_kind: str,
    expected_at: str,
    pallets: int,
    weight_grams: int,
    supplier_code: str | None = None,
    customer_code: str | None = None,
    transfer_code: str | None = None,
    appointment_code: str | None = None,
    destination_customer_code: str | None = None,
    destination_plant_code: str | None = None,
    route_code: str | None = None,
) -> Row:
    code = v.require_code(code, "shipment code")
    lane = get_lane(db, lane_code)
    if lane["status"] != "active":
        raise StateError(f"cross-dock lane {lane_code} is {lane['status']}")
    source_kind = sc.exactly_one_ref(
        source_kind,
        {
            "supplier": supplier_code,
            "customer": customer_code,
            "transfer": transfer_code,
            "appointment": appointment_code,
        },
        SOURCE_KINDS,
        "source kind",
    )
    destination_kind = sc.exactly_one_ref(
        destination_kind,
        {
            "customer": destination_customer_code,
            "plant": destination_plant_code,
            "route": route_code,
        },
        DESTINATION_KINDS,
        "destination kind",
    )
    expected = sc.parse_moment(expected_at, "expected at")
    pallets = sc.require_quantity(pallets, "pallets", 1, 10000)
    if pallets > int(lane["max_pallets"]):
        raise ConflictError(
            f"{pallets} pallets exceed lane {lane_code} capacity {lane['max_pallets']}"
        )
    supplier = sc.supplier_ref(db, supplier_code) if supplier_code else None
    customer = sc.customer_ref(db, customer_code) if customer_code else None
    transfer = sc.transfer_ref(db, transfer_code) if transfer_code else None
    if transfer is not None and int(transfer["to_plant_id"]) != int(lane["plant_id"]):
        raise ConflictError(f"transfer {transfer_code} is not inbound to {lane['plant_code']}")
    appointment = None
    if appointment_code:
        appointment = dock_appointments.get_appointment(db, appointment_code)
        if int(appointment["door_id"]) != int(lane["inbound_door_id"]):
            raise ConflictError(
                f"appointment {appointment_code} is not on lane {lane_code}'s inbound door"
            )
    dest_customer = (
        sc.customer_ref(db, destination_customer_code) if destination_customer_code else None
    )
    dest_plant = sc.plant_ref(db, destination_plant_code) if destination_plant_code else None
    if dest_plant is not None and int(dest_plant["id"]) == int(lane["plant_id"]):
        raise ConflictError("a cross-dock shipment bound for its own plant is not flow-through")
    route = sc.route_ref(db, route_code) if route_code else None
    if route is not None and route["status"] not in ("planned", "dispatched"):
        raise ConflictError(f"route {route_code} is {route['status']}")
    ensure_new_code(db, "crossdock_shipments", code, "cross-dock shipment")
    cursor = db.execute(
        "INSERT INTO crossdock_shipments (code, lane_id, source_kind, supplier_id,"
        " customer_id, transfer_id, appointment_id, destination_kind,"
        " destination_customer_id, destination_plant_id, route_id, expected_at,"
        " pallets, weight_grams, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            lane["id"],
            source_kind,
            sc.optional_ref_id(supplier),
            sc.optional_ref_id(customer),
            sc.optional_ref_id(transfer),
            sc.optional_ref_id(appointment),
            destination_kind,
            sc.optional_ref_id(dest_customer),
            sc.optional_ref_id(dest_plant),
            sc.optional_ref_id(route),
            sc.format_moment(expected),
            pallets,
            sc.require_quantity(weight_grams, "weight grams", 0, 100_000_000),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "crossdock_shipment.create",
        "crossdock_shipment",
        int(cursor.lastrowid or 0),
        {"code": code, "lane": lane_code},
    )
    return get_shipment(db, code)
