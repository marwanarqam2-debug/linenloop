"""Dock doors, supplier windows and appointment capacity/lifecycle."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import (
    delivery_windows,
    dock_appointment_flow,
    dock_appointments,
    dock_doors,
    dock_reports,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from supply_seed import book, seed_dock


def test_door_lifecycle_and_guards(db: Database) -> None:
    seed_dock(db)
    door = dock_doors.get_door(db, "DOCK-IN")
    assert door["plant_code"] == "NORTH"
    assert door["detention_cents_per_quarter"] == 1250
    assert [row["code"] for row in dock_doors.list_doors(db, plant_code="NORTH")] == [
        "DOCK-BI",
        "DOCK-IN",
        "DOCK-OUT",
    ]
    with pytest.raises(ConflictError, match="already exists"):
        dock_doors.add_door(
            db,
            ACTOR,
            "DOCK-IN",
            "NORTH",
            "Again",
            "inbound",
            "06:00",
            "18:00",
            5,
            1000,
            100,
        )
    with pytest.raises(ConflictError, match="closes"):
        dock_doors.add_door(
            db,
            ACTOR,
            "DOCK-X",
            "NORTH",
            "Night",
            "inbound",
            "18:00",
            "06:00",
            5,
            1000,
            100,
        )
    with pytest.raises(ValidationError, match="door kind"):
        dock_doors.add_door(
            db,
            ACTOR,
            "DOCK-Y",
            "NORTH",
            "Side",
            "sideways",
            "06:00",
            "18:00",
            5,
            1000,
            100,
        )
    with pytest.raises(NotFoundError, match="no such plant"):
        dock_doors.add_door(
            db,
            ACTOR,
            "DOCK-Z",
            "NOWHERE",
            "Lost",
            "inbound",
            "06:00",
            "18:00",
            5,
            1000,
            100,
        )
    # A door with an open appointment cannot leave service.
    book(db)
    with pytest.raises(ConflictError, match="open appointment"):
        dock_doors.set_door_status(db, ACTOR, "DOCK-IN", "maintenance")
    dock_appointment_flow.advance_appointment(
        db, ACTOR, "APT-1", "cancel", "2027-01-31T09:00", reason="supplier delayed"
    )
    assert dock_doors.set_door_status(db, ACTOR, "DOCK-IN", "maintenance")["status"] == (
        "maintenance"
    )
    assert dock_doors.set_door_status(db, ACTOR, "DOCK-IN", "active")["status"] == "active"
    assert dock_doors.set_door_status(db, ACTOR, "DOCK-IN", "closed")["status"] == "closed"
    with pytest.raises(StateError, match="cannot move"):
        dock_doors.set_door_status(db, ACTOR, "DOCK-IN", "active")


def test_window_rules(db: Database) -> None:
    seed_dock(db)
    window = delivery_windows.get_window(db, "WIN-1")
    assert window["weekdays"] == "mon,tue,wed,thu,fri"
    assert window["slot_minutes"] == 60
    # Overlapping active window on a shared weekday is a double agreement.
    with pytest.raises(ConflictError, match="already covers"):
        delivery_windows.add_window(
            db,
            ACTOR,
            "WIN-2",
            "CHEMCO",
            "NORTH",
            "mon",
            "2027-06-01",
            "2027-06-30",
            "08:00",
            "10:00",
            60,
            10,
        )
    # A Saturday window does not collide with the weekday one.
    delivery_windows.add_window(
        db,
        ACTOR,
        "WIN-SAT",
        "CHEMCO",
        "NORTH",
        "sat",
        "2027-01-01",
        "2027-12-31",
        "08:00",
        "10:00",
        60,
        10,
    )
    # Window length must divide into slots.
    with pytest.raises(ConflictError, match="divide into"):
        delivery_windows.add_window(
            db,
            ACTOR,
            "WIN-3",
            "CHEMCO",
            "SOUTH",
            "mon",
            "2027-01-01",
            "2027-12-31",
            "08:00",
            "09:30",
            60,
            10,
        )
    assert delivery_windows.set_window_status(db, ACTOR, "WIN-1", "paused")["status"] == ("paused")
    # With every window paused none governs: a 13:00 booking is allowed.
    delivery_windows.set_window_status(db, ACTOR, "WIN-SAT", "paused")
    book(db, scheduled_start="2027-02-01T13:00", scheduled_end="2027-02-01T14:00")
    delivery_windows.set_window_status(db, ACTOR, "WIN-SAT", "active")
    delivery_windows.set_window_status(db, ACTOR, "WIN-1", "active")
    delivery_windows.set_window_status(db, ACTOR, "WIN-1", "retired")
    with pytest.raises(StateError, match="cannot move"):
        delivery_windows.set_window_status(db, ACTOR, "WIN-1", "active")
    assert [row["code"] for row in delivery_windows.list_windows(db, status="active")] == [
        "WIN-SAT"
    ]


def test_booking_window_compliance(db: Database) -> None:
    seed_dock(db)
    # Outside window hours (window ends 12:00).
    with pytest.raises(ConflictError, match="fits no active delivery window"):
        book(db, scheduled_start="2027-02-01T13:00", scheduled_end="2027-02-01T14:00")
    # Off the slot grid.
    with pytest.raises(ConflictError, match="fits no active delivery window"):
        book(db, scheduled_start="2027-02-01T07:20", scheduled_end="2027-02-01T08:20")
    # Weekend: no window governs Saturday except WIN-SAT is absent here,
    # but WIN-1 governs the date range and refuses the weekday.
    with pytest.raises(ConflictError, match="fits no active delivery window"):
        book(db, scheduled_start="2027-02-06T07:00", scheduled_end="2027-02-06T08:00")
    # Duration not a slot multiple.
    with pytest.raises(ConflictError, match="60-minute slots"):
        book(db, scheduled_start="2027-02-01T07:00", scheduled_end="2027-02-01T07:30")
    # A clean two-slot booking works.
    row = book(db, scheduled_end="2027-02-01T09:00")
    assert row["status"] == "requested"
    assert row["supplier_code"] == "CHEMCO"


def test_booking_capacity_conflicts(db: Database) -> None:
    seed_dock(db)
    book(db)
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    # Overlapping the reserving appointment fails at booking time.
    with pytest.raises(ConflictError, match="already reserved by APT-1"):
        book(db, "APT-2", scheduled_start="2027-02-01T07:00", scheduled_end="2027-02-01T08:00")
    # Adjacent slot is fine.
    book(db, "APT-2", scheduled_start="2027-02-01T08:00", scheduled_end="2027-02-01T09:00")
    # Door pallet and weight caps.
    with pytest.raises(ConflictError, match="exceed dock door DOCK-BI capacity 10"):
        book(
            db,
            "APT-3",
            door_code="DOCK-BI",
            pallets=11,
            scheduled_start="2027-02-01T09:00",
            scheduled_end="2027-02-01T10:00",
        )
    with pytest.raises(ConflictError, match="grams exceed"):
        book(
            db,
            "APT-3",
            weight_grams=20_000_001,
            scheduled_start="2027-02-01T09:00",
            scheduled_end="2027-02-01T10:00",
        )
    # Outside operating hours and too-short bookings.
    with pytest.raises(ConflictError, match="operates 06:00 to 18:00"):
        book(
            db,
            "APT-3",
            source_kind="customer_collection",
            supplier_code=None,
            customer_code="HTL-01",
            scheduled_start="2027-02-01T17:30",
            scheduled_end="2027-02-01T18:30",
        )
    with pytest.raises(ConflictError, match="book 15 to 480"):
        book(
            db,
            "APT-3",
            source_kind="customer_collection",
            supplier_code=None,
            customer_code="HTL-01",
            scheduled_start="2027-02-01T09:00",
            scheduled_end="2027-02-01T09:10",
        )
    # Wrong-way door.
    with pytest.raises(ConflictError, match="is outbound"):
        book(
            db,
            "APT-3",
            door_code="DOCK-OUT",
            scheduled_start="2027-02-01T09:00",
            scheduled_end="2027-02-01T10:00",
        )


def test_window_daily_pallet_cap(db: Database) -> None:
    seed_dock(db)
    book(db, pallets=20)
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    # Window allows 30 pallets/day; 20 booked + 11 more breaches it.
    with pytest.raises(ConflictError, match="allows 30 pallets"):
        book(
            db,
            "APT-2",
            pallets=11,
            scheduled_start="2027-02-01T08:00",
            scheduled_end="2027-02-01T09:00",
        )
    book(
        db,
        "APT-2",
        pallets=10,
        scheduled_start="2027-02-01T08:00",
        scheduled_end="2027-02-01T09:00",
    )


def test_vehicle_double_booking(db: Database) -> None:
    seed_dock(db, with_window=False)
    book(
        db,
        source_kind="customer_collection",
        supplier_code=None,
        customer_code="HTL-01",
        vehicle_code="VAN-1",
    )
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    with pytest.raises(ConflictError, match="vehicle is already booked"):
        book(
            db,
            "APT-2",
            door_code="DOCK-BI",
            source_kind="customer_collection",
            supplier_code=None,
            customer_code="HTL-01",
            vehicle_code="VAN-1",
        )


def test_source_reference_rules(db: Database) -> None:
    seed_dock(db, with_window=False)
    with pytest.raises(ConflictError, match="needs a supplier"):
        book(db, supplier_code=None)
    with pytest.raises(ConflictError, match="needs a customer"):
        book(db, source_kind="customer_collection", supplier_code=None)
    from linenloop.carriers import add_carrier

    add_carrier(db, ACTOR, "FASTCO", "Fast Co")
    with pytest.raises(ConflictError, match="name a carrier or an own vehicle"):
        book(
            db,
            source_kind="carrier_delivery",
            supplier_code=None,
            carrier_code="FASTCO",
            vehicle_code="VAN-1",
        )
    with pytest.raises(ConflictError, match="outbound appointment is a route dispatch"):
        book(db, direction="outbound", door_code="DOCK-OUT")
    with pytest.raises(ValidationError, match="UTC datetime"):
        book(db, scheduled_start="2027-02-01")
    with pytest.raises(ValidationError, match="UTC datetime"):
        book(db, scheduled_start="2027-02-01T07:00+02:00")


def test_appointment_lifecycle_and_detention(db: Database) -> None:
    seed_dock(db)
    book(db)
    with pytest.raises(StateError, match="cannot move"):
        dock_appointment_flow.advance_appointment(
            db, ACTOR, "APT-1", "check_in", "2027-02-01T07:05"
        )
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    # Too early, then late by 20 minutes.
    with pytest.raises(ConflictError, match="two hours before"):
        dock_appointment_flow.advance_appointment(
            db, ACTOR, "APT-1", "check_in", "2027-02-01T04:30"
        )
    row = dock_appointment_flow.advance_appointment(
        db, ACTOR, "APT-1", "check_in", "2027-02-01T07:20"
    )
    assert row["late_minutes"] == 20
    row = dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "start", "2027-02-01T07:25")
    assert row["status"] == "unloading"
    # Completes 40 minutes past the 08:00 slot end: 3 quarters at 1250.
    row = dock_appointment_flow.advance_appointment(
        db, ACTOR, "APT-1", "complete", "2027-02-01T08:40"
    )
    assert row["status"] == "completed"
    assert row["detention_minutes"] == 40
    assert row["detention_cents"] == 3750
    with pytest.raises(StateError, match="cannot move"):
        dock_appointment_flow.advance_appointment(
            db, ACTOR, "APT-1", "cancel", "2027-02-01T09:00", reason="too late"
        )


def test_no_show_cancel_and_reschedule(db: Database) -> None:
    seed_dock(db)
    book(db)
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    with pytest.raises(ConflictError, match="cannot be a no-show before"):
        dock_appointment_flow.advance_appointment(
            db, ACTOR, "APT-1", "no_show", "2027-02-01T06:30", reason="absent"
        )
    with pytest.raises(ValidationError, match="reason must not be blank"):
        dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "no_show", "2027-02-01T08:30")
    row = dock_appointment_flow.reschedule_appointment(
        db, ACTOR, "APT-1", "2027-02-01T09:00", "2027-02-01T10:00"
    )
    assert row["scheduled_start"] == "2027-02-01T09:00:00"
    assert row["status"] == "confirmed"
    row = dock_appointment_flow.advance_appointment(
        db, ACTOR, "APT-1", "no_show", "2027-02-01T10:30", reason="never arrived"
    )
    assert row["status"] == "no_show"
    assert row["reason"] == "never arrived"
    with pytest.raises(StateError, match="only requested or"):
        dock_appointment_flow.reschedule_appointment(
            db, ACTOR, "APT-1", "2027-02-02T09:00", "2027-02-02T10:00"
        )


def test_competing_requests_and_dock_report(db: Database) -> None:
    seed_dock(db)
    book(db)
    book(db, "APT-2")  # same slot, both merely requested: allowed
    report = dock_reports.dock_report(db, "NORTH", "2027-02-01")
    assert len(report["conflicts"]) == 1
    conflict = report["conflicts"][0]
    assert conflict["door_code"] == "DOCK-IN"
    assert {conflict["appointment"], conflict["competing"]} == {"APT-1", "APT-2"}
    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    # The loser can no longer confirm over the winner.
    with pytest.raises(ConflictError, match="already reserved by APT-1"):
        dock_appointment_flow.advance_appointment(db, ACTOR, "APT-2", "confirm", "2027-01-31T10:00")
    report = dock_reports.dock_report(db, "NORTH", "2027-02-01")
    doors = {row["door_code"]: row for row in report["doors"]}
    assert doors["DOCK-IN"]["booked_minutes"] == 60
    assert doors["DOCK-IN"]["operating_minutes"] == 720
    assert doors["DOCK-IN"]["utilisation_bps"] == 833
    assert doors["DOCK-IN"]["requested"] == 1
    assert report["booked_minutes"] == 60


def test_appointment_listing_filters(db: Database) -> None:
    seed_dock(db)
    book(db)
    book(db, "APT-2", scheduled_start="2027-02-02T07:00", scheduled_end="2027-02-02T08:00")
    assert [r["code"] for r in dock_appointments.list_appointments(db)] == ["APT-1", "APT-2"]
    assert [r["code"] for r in dock_appointments.list_appointments(db, on_date="2027-02-02")] == [
        "APT-2"
    ]
    assert dock_appointments.list_appointments(db, status="completed") == []
    with pytest.raises(ValidationError, match="status must be one of"):
        dock_appointments.list_appointments(db, status="pending")


def test_purchase_order_appointment(db: Database) -> None:
    from conftest import make_chemco, make_customer, make_item, make_plant, sent_chemco_order

    make_plant(db)
    make_customer(db)
    make_item(db, weight_grams=650)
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
    make_chemco(db)
    sent_chemco_order(db)
    row = book(db, purchase_order_code="PO-1")
    assert row["purchase_order_code"] == "PO-1"
    with pytest.raises(ConflictError, match="belongs on a supplier delivery"):
        book(
            db,
            "APT-2",
            source_kind="customer_collection",
            supplier_code=None,
            customer_code="HTL-01",
            purchase_order_code="PO-1",
            scheduled_start="2027-02-01T09:00",
            scheduled_end="2027-02-01T10:00",
        )
