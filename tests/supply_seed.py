"""Seeding helpers shared by the supply-chain test modules.

One canonical site: plant NORTH (plus SOUTH for destinations),
customer HTL-01, item SHT-Q, supplier CHEMCO, vehicle VAN-1, an
inbound and an outbound dock door, and a weekday-morning supplier
window. 2027-02-01 is a Monday, so window arithmetic in the tests
reads directly off the calendar. Each test states only what it
varies.
"""

from __future__ import annotations

from typing import Any

from conftest import ACTOR, make_customer, make_item, make_plant
from linenloop import (
    crossdock,
    delivery_windows,
    dock_appointments,
    dock_doors,
    returns_centres,
    returns_intakes,
    trolleys,
)
from linenloop.db import Database, Row
from linenloop.suppliers import add_supplier
from linenloop.vehicles import add_vehicle


def seed_base(db: Database) -> None:
    make_plant(db)
    make_plant(db, code="SOUTH", name="South plant")
    make_customer(db)
    make_item(db, weight_grams=650)
    add_supplier(db, ACTOR, "CHEMCO", "Chem Co", payment_terms_days=30)
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", 800000, 2000)


def seed_dock(db: Database, *, with_window: bool = True) -> None:
    seed_base(db)
    dock_doors.add_door(
        db,
        ACTOR,
        "DOCK-IN",
        "NORTH",
        "Inbound 1",
        "inbound",
        "06:00",
        "18:00",
        20,
        20_000_000,
        1250,
    )
    dock_doors.add_door(
        db,
        ACTOR,
        "DOCK-OUT",
        "NORTH",
        "Outbound 1",
        "outbound",
        "06:00",
        "18:00",
        20,
        20_000_000,
        1250,
    )
    dock_doors.add_door(
        db,
        ACTOR,
        "DOCK-BI",
        "NORTH",
        "Flex 1",
        "bidirectional",
        "06:00",
        "18:00",
        10,
        10_000_000,
        1000,
    )
    if with_window:
        delivery_windows.add_window(
            db,
            ACTOR,
            "WIN-1",
            "CHEMCO",
            "NORTH",
            "mon,tue,wed,thu,fri",
            "2027-01-01",
            "2027-12-31",
            "06:00",
            "12:00",
            60,
            30,
        )


def book(db: Database, code: str = "APT-1", **kwargs: Any) -> Row:
    values: dict[str, Any] = {
        "door_code": "DOCK-IN",
        "direction": "inbound",
        "source_kind": "supplier_delivery",
        "scheduled_start": "2027-02-01T07:00",
        "scheduled_end": "2027-02-01T08:00",
        "pallets": 5,
        "pieces": 100,
        "weight_grams": 65000,
        "supplier_code": "CHEMCO",
    }
    values.update(kwargs)
    return dock_appointments.book_appointment(db, ACTOR, code, **values)


def seed_lane(db: Database, **kwargs: Any) -> Row:
    seed_dock(db)
    values: dict[str, Any] = {
        "plant_code": "NORTH",
        "name": "Lane 1",
        "inbound_door_code": "DOCK-IN",
        "outbound_door_code": "DOCK-OUT",
        "max_pallets": 10,
        "target_dwell_minutes": 240,
    }
    values.update(kwargs)
    return crossdock.add_lane(db, ACTOR, "LANE-1", **values)


def seed_shipment(db: Database, code: str = "XD-1", **kwargs: Any) -> Row:
    values: dict[str, Any] = {
        "lane_code": "LANE-1",
        "source_kind": "supplier",
        "destination_kind": "customer",
        "expected_at": "2027-02-01T07:30",
        "pallets": 4,
        "weight_grams": 65000,
        "supplier_code": "CHEMCO",
        "destination_customer_code": "HTL-01",
    }
    values.update(kwargs)
    return crossdock.create_shipment(db, ACTOR, code, **values)


def seed_centre(db: Database, **kwargs: Any) -> Row:
    seed_base(db)
    values: dict[str, Any] = {
        "plant_code": "NORTH",
        "name": "Returns centre",
        "daily_capacity_pieces": 1000,
        "wash_cents_per_piece": 35,
        "repair_cents_per_piece": 180,
        "downgrade_cents_per_piece": 20,
        "disposal_cents_per_piece": 90,
    }
    values.update(kwargs)
    return returns_centres.add_centre(db, ACTOR, "CTR-1", **values)


def seed_intake(db: Database, code: str = "RET-1", pieces: int = 100, **kwargs: Any) -> Row:
    values: dict[str, Any] = {
        "centre_code": "CTR-1",
        "source_kind": "customer_return",
        "received_at": "2027-02-01T09:00",
        "declared_pieces": pieces,
        "customer_code": "HTL-01",
    }
    values.update(kwargs)
    intake = returns_intakes.open_intake(db, ACTOR, code, **values)
    returns_intakes.add_line(db, ACTOR, code, "SHT-Q", pieces)
    return intake


def seed_counted_intake(db: Database, code: str = "RET-1", pieces: int = 100) -> Row:
    seed_intake(db, code, pieces)
    return returns_intakes.count_intake(db, ACTOR, code, pieces, "2027-02-01T10:00")


def seed_trolley(db: Database, code: str = "TRL-1", **kwargs: Any) -> Row:
    values: dict[str, Any] = {
        "kind": "cage",
        "home_plant_code": "NORTH",
        "name": "Cage 1",
        "capacity_pieces": 200,
        "capacity_grams": 300000,
        "purchase_cost_cents": 45000,
        "acquired_on": "2026-01-15",
        "useful_life_months": 60,
        "service_interval_days": 90,
    }
    values.update(kwargs)
    return trolleys.add_trolley(db, ACTOR, code, **values)
