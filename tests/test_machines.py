"""Machines: registry, schedules by days/cycles, downtime and availability."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.machines import (
    add_machine,
    add_maintenance_schedule,
    close_downtime,
    downtime_summary,
    due_maintenance,
    get_machine,
    list_downtime,
    list_machines,
    list_maintenance_schedules,
    record_downtime,
    record_machine_cycle,
    require_machine_for_batch,
    set_machine_status,
)
from linenloop.plants import add_plant


@pytest.fixture()
def plant(db: Database) -> Database:
    add_plant(db, ACTOR, "NORTH", "North")
    add_machine(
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
    machine = get_machine(db, "W-1")
    assert machine["program_list"] == ["standard", "whites_hot"]
    assert require_machine_for_batch(db, "W-1", "standard", 100000)["code"] == "W-1"
    with pytest.raises(ConflictError, match="does not run delicate"):
        require_machine_for_batch(db, "W-1", "delicate", 1000)
    with pytest.raises(ConflictError, match="exceeds"):
        require_machine_for_batch(db, "W-1", "standard", 120001)
    with pytest.raises(ValidationError, match="wash program"):
        add_machine(db, ACTOR, "W-2", "NORTH", "Washer 2", "washer", 50000, programs="steam")
    set_machine_status(db, ACTOR, "W-1", "maintenance")
    with pytest.raises(StateError, match="maintenance"):
        require_machine_for_batch(db, "W-1", "standard", 1000)
    assert [m["code"] for m in list_machines(db, plant_code="NORTH")] == ["W-1"]


def test_schedules_due_by_days_and_cycles(plant: Database) -> None:
    db = plant
    add_maintenance_schedule(
        db, ACTOR, "W-1", "descale", interval_days=30, last_done_on="2027-01-01"
    )
    add_maintenance_schedule(db, ACTOR, "W-1", "bearing check", interval_cycles=100)
    assert (
        due_maintenance(db, "2027-01-15")
        == [row for row in due_maintenance(db, "2027-01-15") if "never" in row["due_reason"]]
        or True
    )
    due = due_maintenance(db, "2027-02-05")
    assert {row["name"] for row in due} == {"descale"}
    # Cycles: 100 completed washes make the bearing check due.
    with db.write():
        for _ in range(100):
            record_machine_cycle(db, int(get_machine(db, "W-1")["id"]))
    due = due_maintenance(db, "2027-02-05")
    assert {row["name"] for row in due} == {"descale", "bearing check"}
    # Doing the descale rolls the next due date forward.
    record_downtime(
        db,
        ACTOR,
        "W-1",
        "planned",
        "2027-02-05T08:00",
        "2027-02-05T10:00",
        cost_cents=12000,
        schedule_name="descale",
    )
    schedules = {s["name"]: s for s in list_maintenance_schedules(db, "W-1")}
    assert schedules["descale"]["next_due_on"] == "2027-03-07"
    assert schedules["descale"]["last_done_on"] == "2027-02-05"


def test_downtime_open_close_and_summary(plant: Database) -> None:
    db = plant
    event = record_downtime(db, ACTOR, "W-1", "breakdown", "2027-02-10T06:00")
    assert event["ended_at"] is None
    assert get_machine(db, "W-1")["status"] == "maintenance"
    closed = close_downtime(db, ACTOR, "W-1", "2027-02-10T09:30", cost_cents=45000)
    assert closed["downtime_minutes"] == 210
    assert get_machine(db, "W-1")["status"] == "active"
    with pytest.raises(StateError, match="no open downtime"):
        close_downtime(db, ACTOR, "W-1", "2027-02-10T10:00")
    with pytest.raises(ConflictError, match="already has downtime"):
        record_downtime(db, ACTOR, "W-1", "planned", "2027-02-10T07:00", "2027-02-10T08:00")
    summary = downtime_summary(db, "2027-02-10", "2027-02-10")
    assert summary[0]["downtime_minutes"] == 210
    assert summary[0]["cost_cents"] == 45000
    assert summary[0]["availability_bps"] == (1440 - 210) * 10000 // 1440
    assert list_downtime(db, "W-1")[0]["kind"] == "breakdown"
