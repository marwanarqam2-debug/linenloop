"""Cross-dock lanes, sortation arithmetic, dwell and flow rules."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import crossdock, crossdock_flow, crossdock_reports, crossdock_sortation
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from supply_seed import book, seed_lane, seed_shipment


def _receive(db: Database, code: str = "XD-1", at: str = "2027-02-01T07:40") -> None:
    crossdock_flow.advance_shipment(db, ACTOR, code, "receive", at)


def test_lane_rules(db: Database) -> None:
    seed_lane(db)
    lane = crossdock.get_lane(db, "LANE-1")
    assert lane["inbound_door_code"] == "DOCK-IN"
    assert lane["target_dwell_minutes"] == 240
    with pytest.raises(ConflictError, match="distinct inbound and outbound"):
        crossdock.add_lane(db, ACTOR, "LANE-2", "NORTH", "Loop", "DOCK-BI", "DOCK-BI", 5, 60)
    with pytest.raises(ConflictError, match="is outbound"):
        crossdock.add_lane(db, ACTOR, "LANE-2", "NORTH", "Backwards", "DOCK-OUT", "DOCK-IN", 5, 60)
    seed_shipment(db)
    with pytest.raises(ConflictError, match="open shipment"):
        crossdock.set_lane_status(db, ACTOR, "LANE-1", "paused")
    crossdock_flow.advance_shipment(
        db, ACTOR, "XD-1", "cancel", "2027-02-01T07:00", reason="supplier cancelled"
    )
    assert crossdock.set_lane_status(db, ACTOR, "LANE-1", "paused")["status"] == "paused"
    with pytest.raises(StateError, match="is paused"):
        seed_shipment(db, "XD-2")


def test_shipment_reference_rules(db: Database) -> None:
    seed_lane(db)
    with pytest.raises(ConflictError, match="exactly the supplier reference"):
        seed_shipment(db, customer_code="HTL-01")
    with pytest.raises(ConflictError, match="exactly the customer reference"):
        seed_shipment(db, destination_plant_code="SOUTH")
    with pytest.raises(ConflictError, match="not flow-through"):
        seed_shipment(
            db,
            destination_kind="plant",
            destination_customer_code=None,
            destination_plant_code="NORTH",
        )
    with pytest.raises(ConflictError, match="exceed lane LANE-1 capacity 10"):
        seed_shipment(db, pallets=11)
    row = seed_shipment(db)
    assert row["status"] == "expected"
    assert row["pieces_expected"] == 0


def test_full_flow_through_with_dwell(db: Database) -> None:
    seed_lane(db)
    seed_shipment(db)
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 100)
    _receive(db)
    line = crossdock_sortation.record_sort(
        db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 60, 5, "2027-02-01T08:10"
    )
    assert line["quantity_sorted"] == 60
    assert line["quantity_damaged"] == 5
    assert crossdock.get_shipment(db, "XD-1")["status"] == "sorting"
    # Staging refuses while 35 pieces are unaccounted for.
    with pytest.raises(ConflictError, match="unaccounted lines: SHT-Q"):
        crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "stage", "2027-02-01T08:20")
    crossdock_sortation.record_sort(db, ACTOR, "XD-1", "SHT-Q", "BIN-B", 35, 0, "2027-02-01T08:30")
    crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "stage", "2027-02-01T08:35")
    with pytest.raises(ConflictError, match="sorted 95"):
        crossdock_sortation.load_line(db, ACTOR, "XD-1", "SHT-Q", 96, "2027-02-01T09:00")
    crossdock_sortation.load_line(db, ACTOR, "XD-1", "SHT-Q", 95, "2027-02-01T09:00")
    row = crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "depart", "2027-02-01T10:40")
    assert row["status"] == "departed"
    assert row["dwell_minutes"] == 180  # 07:40 -> 10:40
    assert row["dwell_breach"] == 0
    assert row["pieces_loaded"] == 95
    assert row["pieces_damaged"] == 5


def test_sortation_arithmetic_guards(db: Database) -> None:
    seed_lane(db)
    seed_shipment(db)
    with pytest.raises(ConflictError, match="has no lines"):
        _receive(db)
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 10)
    with pytest.raises(ConflictError, match="already has a line"):
        crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 5)
    _receive(db)
    with pytest.raises(StateError, match="lines declare before receipt"):
        crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 5)
    with pytest.raises(ConflictError, match="sorted pieces, damaged pieces, or both"):
        crossdock_sortation.record_sort(
            db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 0, 0, "2027-02-01T08:00"
        )
    with pytest.raises(ConflictError, match="expects 10"):
        crossdock_sortation.record_sort(
            db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 9, 2, "2027-02-01T08:00"
        )
    with pytest.raises(ConflictError, match="cannot precede receipt"):
        crossdock_sortation.record_sort(
            db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 1, 0, "2027-02-01T07:00"
        )


def test_lane_capacity_on_receipt(db: Database) -> None:
    seed_lane(db, max_pallets=6)
    seed_shipment(db, pallets=4)
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 10)
    _receive(db)
    seed_shipment(db, "XD-2", pallets=3)
    crossdock_sortation.add_line(db, ACTOR, "XD-2", "SHT-Q", 10)
    with pytest.raises(ConflictError, match="holds 6 pallets; 4 are on it"):
        _receive(db, "XD-2", "2027-02-01T08:00")


def test_hold_release_and_cancel_rules(db: Database) -> None:
    seed_lane(db)
    seed_shipment(db)
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 10)
    _receive(db)
    crossdock_sortation.record_sort(db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 4, 0, "2027-02-01T08:00")
    with pytest.raises(StateError, match="cannot move from sorting to cancelled"):
        crossdock_flow.advance_shipment(
            db, ACTOR, "XD-1", "cancel", "2027-02-01T08:10", reason="changed mind"
        )
    row = crossdock_flow.advance_shipment(
        db, ACTOR, "XD-1", "hold", "2027-02-01T08:10", reason="quality check"
    )
    assert row["status"] == "held"
    assert row["held_from"] == "sorting"
    with pytest.raises(StateError, match="sorting needs received"):
        crossdock_sortation.record_sort(
            db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 1, 0, "2027-02-01T08:20"
        )
    row = crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "release", "2027-02-01T08:30")
    assert row["status"] == "sorting"
    assert row["held_from"] == ""


def test_dwell_breach_and_report(db: Database) -> None:
    seed_lane(db, target_dwell_minutes=120)
    seed_shipment(db)
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 10)
    _receive(db)  # 07:40
    report = crossdock_reports.dwell_report(db, "2027-02-01T09:00")
    assert report["open_breaches"] == 0
    assert report["open"][0]["age_minutes"] == 80
    report = crossdock_reports.dwell_report(db, "2027-02-01T10:00")
    assert report["open_breaches"] == 1
    assert report["open"][0]["breach"] is True
    crossdock_sortation.record_sort(db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 10, 0, "2027-02-01T10:05")
    crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "stage", "2027-02-01T10:10")
    crossdock_sortation.load_line(db, ACTOR, "XD-1", "SHT-Q", 10, "2027-02-01T10:20")
    row = crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "depart", "2027-02-01T10:40")
    assert row["dwell_minutes"] == 180
    assert row["dwell_breach"] == 1
    report = crossdock_reports.dwell_report(db, "2027-02-01T12:00")
    assert report["departed"] == 1
    assert report["departed_breaches"] == 1
    assert report["average_dwell_minutes"] == 180
    assert report["breach_bps"] == 10000
    assert report["open"] == []


def test_appointment_sourced_shipment(db: Database) -> None:
    seed_lane(db)
    book(db)  # APT-1 on DOCK-IN 07:00-08:00
    seed_shipment(db, source_kind="appointment", supplier_code=None, appointment_code="APT-1")
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 10)
    # Vehicle has not checked in yet: receipt is refused.
    with pytest.raises(ConflictError, match="not unloading or completed"):
        _receive(db)
    from linenloop import dock_appointment_flow

    for action, at in (
        ("confirm", "2027-01-31T09:00"),
        ("check_in", "2027-02-01T07:05"),
        ("start", "2027-02-01T07:10"),
    ):
        dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", action, at)
    _receive(db)
    assert crossdock.get_shipment(db, "XD-1")["status"] == "received"


def test_route_vehicle_capacity(db: Database) -> None:
    from linenloop.routes import create_route
    from linenloop.vehicles import add_vehicle

    seed_lane(db)
    add_vehicle(db, ACTOR, "VAN-SMALL", "Small van", 100000, 50)
    create_route(db, ACTOR, "R-1", "Morning", "2027-02-01", "VAN-SMALL")
    seed_shipment(
        db,
        destination_kind="route",
        destination_customer_code=None,
        route_code="R-1",
        weight_grams=10000,
    )
    crossdock_sortation.add_line(db, ACTOR, "XD-1", "SHT-Q", 60)
    _receive(db)
    crossdock_sortation.record_sort(db, ACTOR, "XD-1", "SHT-Q", "BIN-A", 60, 0, "2027-02-01T08:00")
    crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "stage", "2027-02-01T08:10")
    crossdock_sortation.load_line(db, ACTOR, "XD-1", "SHT-Q", 60, "2027-02-01T08:20")
    # 60 loaded pieces exceed the 50-piece vehicle.
    with pytest.raises(ConflictError, match="carries 50 pieces; 60 are loaded"):
        crossdock_flow.advance_shipment(db, ACTOR, "XD-1", "depart", "2027-02-01T08:30")


def test_shipment_listing(db: Database) -> None:
    seed_lane(db)
    seed_shipment(db)
    seed_shipment(db, "XD-2", expected_at="2027-02-01T09:30")
    assert [r["code"] for r in crossdock.list_shipments(db, lane_code="LANE-1")] == [
        "XD-1",
        "XD-2",
    ]
    assert crossdock.list_shipments(db, status="departed") == []
    assert [r["code"] for r in crossdock.list_lanes(db, plant_code="NORTH")] == ["LANE-1"]
