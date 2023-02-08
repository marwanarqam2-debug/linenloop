"""Vehicle service schedules, events, due and cost reports."""

from __future__ import annotations

import pytest

from linenloop import fuel
from linenloop import vehicle_maintenance as vm
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.vehicles import add_vehicle, set_vehicle_status

ACTOR = "sam"


@pytest.fixture()
def seeded(db: Database) -> None:
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", capacity_grams=800000, capacity_pieces=2000)
    add_vehicle(db, ACTOR, "VAN-2", "Transit", capacity_grams=600000, capacity_pieces=1500)


def test_schedule_computes_next_due(db: Database, seeded: None) -> None:
    row = vm.set_schedule(
        db,
        ACTOR,
        "VAN-1",
        "service",
        interval_days=90,
        interval_km=10000,
        last_done_on="2027-01-01",
        last_odometer_km=50000,
    )
    assert row["next_due_on"] == "2027-04-01"
    assert row["next_due_km"] == 60000
    assert row["vehicle_code"] == "VAN-1"
    # Replacing a schedule updates in place, one row per kind.
    row = vm.set_schedule(
        db, ACTOR, "VAN-1", "service", interval_days=30, last_done_on="2027-01-01"
    )
    assert row["next_due_on"] == "2027-01-31"
    assert row["next_due_km"] is None
    assert len(vm.list_schedules(db, "VAN-1")) == 1
    with pytest.raises(ValidationError):
        vm.set_schedule(db, ACTOR, "VAN-1", "tyres")
    with pytest.raises(ValidationError):
        vm.set_schedule(db, ACTOR, "VAN-1", "tyres", interval_days=0)
    with pytest.raises(StateError):
        vm.get_schedule(db, "VAN-1", "brakes")


def test_record_event_advances_schedule(db: Database, seeded: None) -> None:
    vm.set_schedule(
        db,
        ACTOR,
        "VAN-1",
        "brakes",
        interval_days=180,
        interval_km=20000,
        last_done_on="2026-07-01",
        last_odometer_km=40000,
    )
    event = vm.record_event(
        db,
        ACTOR,
        "M-1",
        "VAN-1",
        "brakes",
        "2027-01-15",
        58000,
        cost_cents=25000,
        downtime_hours=4,
        provider="Brake Co",
    )
    assert event["vehicle_code"] == "VAN-1"
    assert event["cost_cents"] == 25000
    schedule = vm.get_schedule(db, "VAN-1", "brakes")
    assert schedule["last_done_on"] == "2027-01-15"
    assert schedule["last_odometer_km"] == 58000
    assert schedule["next_due_on"] == "2027-07-14"
    assert schedule["next_due_km"] == 78000
    with pytest.raises(ConflictError):
        vm.record_event(db, ACTOR, "M-1", "VAN-1", "tyres", "2027-01-16", 58100)
    assert [e["code"] for e in vm.list_events(db, "VAN-1")] == ["M-1"]
    assert vm.list_events(db, kind="tyres") == []


def test_event_odometer_must_not_go_backwards(db: Database, seeded: None) -> None:
    vm.record_event(db, ACTOR, "M-1", "VAN-1", "service", "2027-01-10", 50000)
    with pytest.raises(ValidationError):
        vm.record_event(db, ACTOR, "M-2", "VAN-1", "tyres", "2027-01-11", 49999)
    # Fuel readings count as known odometer too.
    fuel.record_purchase(
        db, ACTOR, "F-1", "VAN-2", "2027-01-10", 40000, 6000, 70000, full_tank=True
    )
    with pytest.raises(ValidationError):
        vm.record_event(db, ACTOR, "M-3", "VAN-2", "service", "2027-01-11", 69999)
    assert vm.known_odometer_km(db, 1) == 50000


def test_retired_vehicle_refuses_work(db: Database, seeded: None) -> None:
    set_vehicle_status(db, ACTOR, "VAN-2", "retired")
    with pytest.raises(StateError):
        vm.set_schedule(db, ACTOR, "VAN-2", "service", interval_days=90)
    with pytest.raises(StateError):
        vm.record_event(db, ACTOR, "M-1", "VAN-2", "service", "2027-01-10", 1000)


def test_due_report_overdue_due_and_no_baseline(db: Database, seeded: None) -> None:
    vm.set_schedule(
        db, ACTOR, "VAN-1", "service", interval_days=90, last_done_on="2026-10-01"
    )  # due 2026-12-30: overdue at 2027-01-15
    vm.set_schedule(
        db, ACTOR, "VAN-1", "inspection", interval_days=365, last_done_on="2026-02-01"
    )  # due 2027-02-01: within 30 days
    vm.set_schedule(db, ACTOR, "VAN-2", "tyres", interval_km=20000)  # no baseline
    vm.set_schedule(
        db, ACTOR, "VAN-2", "brakes", interval_days=365, last_done_on="2027-01-01"
    )  # not due
    rows = vm.due_report(db, "2027-01-15")
    assert [(r["vehicle_code"], r["kind"], r["status"]) for r in rows] == [
        ("VAN-1", "service", "overdue"),
        ("VAN-1", "inspection", "due"),
        ("VAN-2", "tyres", "no_baseline"),
    ]
    assert rows[0]["days_left"] == -16
    assert rows[0]["active_overdue"] is True
    assert rows[1]["days_left"] == 17
    assert rows[2]["next_due_on"] is None
    assert rows[2]["active_overdue"] is False


def test_due_report_by_odometer(db: Database, seeded: None) -> None:
    vm.set_schedule(db, ACTOR, "VAN-1", "service", interval_km=10000, last_odometer_km=50000)
    fuel.record_purchase(
        db, ACTOR, "F-1", "VAN-1", "2027-01-10", 40000, 6000, 59500, full_tank=True
    )
    rows = vm.due_report(db, "2027-01-15", within_km=1000)
    assert len(rows) == 1
    assert rows[0]["status"] == "due"
    assert rows[0]["km_left"] == 500
    assert rows[0]["known_odometer_km"] == 59500
    fuel.record_purchase(db, ACTOR, "F-2", "VAN-1", "2027-01-14", 10000, 1500, 60100)
    rows = vm.due_report(db, "2027-01-15")
    assert rows[0]["status"] == "overdue"
    assert rows[0]["km_left"] == -100


def test_downtime_and_cost_per_km_reports(db: Database, seeded: None) -> None:
    vm.record_event(
        db,
        ACTOR,
        "M-1",
        "VAN-1",
        "service",
        "2027-01-05",
        50000,
        cost_cents=20000,
        downtime_hours=8,
    )
    vm.record_event(
        db, ACTOR, "M-2", "VAN-1", "tyres", "2027-01-20", 52000, cost_cents=30000, downtime_hours=2
    )
    vm.record_event(
        db, ACTOR, "M-3", "VAN-2", "brakes", "2027-01-10", 30000, cost_cents=10000, downtime_hours=5
    )
    downtime = vm.downtime_report(db, "2027-01-01", "2027-01-31")
    assert [
        (r["vehicle_code"], r["events"], r["downtime_hours"], r["cost_cents"]) for r in downtime
    ] == [("VAN-1", 2, 10, 50000), ("VAN-2", 1, 5, 10000)]
    cost = vm.cost_per_km_report(db, "2027-01-01", "2027-01-31")
    rows = {row["vehicle_code"]: row for row in cost}
    assert rows["VAN-1"]["distance_km"] == 2000
    assert rows["VAN-1"]["cost_milli_cents_per_km"] == 25000
    # One event: spend but no span, so no rate is fabricated.
    assert rows["VAN-2"]["distance_km"] == 0
    assert rows["VAN-2"]["cost_milli_cents_per_km"] is None
    assert vm.downtime_report(db, "2027-02-01", "2027-02-28") == []
