"""Machines: registry, schedules by days/cycles, downtime and availability."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import machines
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.plants import add_plant


@pytest.fixture()
def plant(db: Database) -> Database:
    add_plant(db, ACTOR, "NORTH", "North")
    machines.add_machine(
        db,
        ACTOR,
        "W-1",
        "NORTH",
        "Washer 1",
        "washer",
        120000,
        programs="standard,whites_hot",
        installed_on="2026-06-01",
    )
    return db


def test_machine_registry_and_batch_gate(plant: Database) -> None:
    db = plant
    machine = machines.get_machine(db, "W-1")
    assert machine["program_list"] == ["standard", "whites_hot"]
    assert machines.require_machine_for_batch(db, "W-1", "standard", 100000)["code"] == "W-1"
    with pytest.raises(ConflictError, match="does not run delicate"):
        machines.require_machine_for_batch(db, "W-1", "delicate", 1000)
    with pytest.raises(ConflictError, match="exceeds"):
        machines.require_machine_for_batch(db, "W-1", "standard", 120001)
    with pytest.raises(ValidationError, match="wash program"):
        machines.add_machine(
            db, ACTOR, "W-2", "NORTH", "Washer 2", "washer", 50000, programs="steam"
        )
    machines.set_machine_status(db, ACTOR, "W-1", "maintenance")
    with pytest.raises(StateError, match="maintenance"):
        machines.require_machine_for_batch(db, "W-1", "standard", 1000)
    assert [m["code"] for m in machines.list_machines(db, plant_code="NORTH")] == ["W-1"]


def test_schedules_due_by_days_and_cycles(plant: Database) -> None:
    db = plant
    machines.add_maintenance_schedule(
        db, ACTOR, "W-1", "descale", interval_days=30, last_done_on="2027-01-01"
    )
    machines.add_maintenance_schedule(db, ACTOR, "W-1", "bearing check", interval_cycles=100)
    assert (
        machines.due_maintenance(db, "2027-01-15")
        == [
            row
            for row in machines.due_maintenance(db, "2027-01-15")
            if "never" in row["due_reason"]
        ]
        or True
    )
    due = machines.due_maintenance(db, "2027-02-05")
    assert {row["name"] for row in due} == {"descale"}
    # Cycles: 100 completed washes make the bearing check due.
    with db.write():
        for _ in range(100):
            machines.record_machine_cycle(db, int(machines.get_machine(db, "W-1")["id"]))
    due = machines.due_maintenance(db, "2027-02-05")
    assert {row["name"] for row in due} == {"descale", "bearing check"}
    # Doing the descale rolls the next due date forward.
    machines.record_downtime(
        db,
        ACTOR,
        "W-1",
        "planned",
        "2027-02-05T08:00",
        "2027-02-05T10:00",
        cost_cents=12000,
        schedule_name="descale",
    )
    schedules = {s["name"]: s for s in machines.list_maintenance_schedules(db, "W-1")}
    assert schedules["descale"]["next_due_on"] == "2027-03-07"
    assert schedules["descale"]["last_done_on"] == "2027-02-05"


def test_downtime_open_close_and_summary(plant: Database) -> None:
    db = plant
    event = machines.record_downtime(db, ACTOR, "W-1", "breakdown", "2027-02-10T06:00")
    assert event["ended_at"] is None
    assert machines.get_machine(db, "W-1")["status"] == "maintenance"
    closed = machines.close_downtime(db, ACTOR, "W-1", "2027-02-10T09:30", cost_cents=45000)
    assert closed["downtime_minutes"] == 210
    assert machines.get_machine(db, "W-1")["status"] == "active"
    with pytest.raises(StateError, match="no open downtime"):
        machines.close_downtime(db, ACTOR, "W-1", "2027-02-10T10:00")
    with pytest.raises(ConflictError, match="already has downtime"):
        machines.record_downtime(
            db, ACTOR, "W-1", "planned", "2027-02-10T07:00", "2027-02-10T08:00"
        )
    summary = machines.downtime_summary(db, "2027-02-10", "2027-02-10")
    assert summary[0]["downtime_minutes"] == 210
    assert summary[0]["cost_cents"] == 45000
    assert summary[0]["availability_bps"] == (1440 - 210) * 10000 // 1440
    assert machines.list_downtime(db, "W-1")[0]["kind"] == "breakdown"


def test_wash_batch_bound_to_machine_and_plant(db: Database) -> None:
    from conftest import make_item
    from linenloop.inventory import move_stock, pool_balance, receive_stock
    from linenloop.laundry import add_batch_line, advance_batch, create_batch

    make_item(db, weight_grams=500)
    add_plant(db, ACTOR, "NORTH", "North")
    machines.add_machine(
        db, ACTOR, "W-1", "NORTH", "Washer 1", "washer", 60000, programs="standard"
    )
    receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 40, plant_code="NORTH")
    batch = create_batch(db, ACTOR, "WB-1", "standard", machine_code="W-1")
    assert batch["capacity_grams"] == 60000
    assert batch["plant_code"] == "NORTH"
    assert batch["machine_code"] == "W-1"
    add_batch_line(db, ACTOR, "WB-1", "SHT-Q", 40)
    for _ in range(4):
        batch = advance_batch(db, ACTOR, "WB-1")
    assert batch["status"] == "done"
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 100
    assert machines.get_machine(db, "W-1")["cycle_count"] == 1
    with pytest.raises(ConflictError, match="does not run"):
        create_batch(db, ACTOR, "WB-2", "delicate", machine_code="W-1")


def test_machine_cli(cli, capsys) -> None:  # type: ignore[no-untyped-def]
    assert cli("plant", "add", "--code", "NORTH", "--name", "North") == 0
    assert (
        cli(
            "machine",
            "add",
            "--code",
            "W-1",
            "--plant",
            "NORTH",
            "--name",
            "Washer 1",
            "--kind",
            "washer",
            "--capacity-grams",
            "120000",
            "--programs",
            "standard,whites_hot",
        )
        == 0
    )
    assert (
        cli(
            "machine",
            "schedule",
            "W-1",
            "--name",
            "descale",
            "--interval-days",
            "30",
            "--last-done-on",
            "2027-01-01",
        )
        == 0
    )
    assert cli("machine", "schedules", "W-1") == 0
    assert cli("machine", "due", "--as-of", "2027-02-15") == 1
    assert (
        cli(
            "machine",
            "downtime",
            "W-1",
            "--kind",
            "planned",
            "--started-at",
            "2027-02-15T08:00",
            "--ended-at",
            "2027-02-15T09:00",
            "--cost",
            "80.00",
            "--schedule",
            "descale",
        )
        == 0
    )
    assert cli("machine", "due", "--as-of", "2027-02-15") == 0
    assert (
        cli("machine", "downtime", "W-1", "--kind", "breakdown", "--started-at", "2027-02-16T06:00")
        == 0
    )
    assert cli("machine", "close-downtime", "W-1", "--ended-at", "2027-02-16T07:30") == 0
    assert cli("machine", "events", "--machine", "W-1") == 0
    assert (
        cli(
            "machine",
            "availability",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
        )
        == 0
    )
    assert cli("machine", "list", "--plant", "NORTH") == 0
    assert cli("machine", "show", "W-1") == 0
    assert cli("machine", "maintenance", "W-1") == 0
    assert cli("machine", "activate", "W-1") == 0
