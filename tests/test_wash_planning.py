"""Wash planning service: calendars, schedule runs, applying."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item, make_machine, make_plant
from linenloop.db import Database
from linenloop.deliveries import add_delivery_line, plan_delivery
from linenloop.errors import StateError, ValidationError
from linenloop.inventory import move_stock, receive_stock
from linenloop.laundry import add_batch_line, create_batch, get_batch
from linenloop.wash_planning import (
    add_machine_blackout,
    apply_schedule,
    create_schedule,
    get_schedule,
    list_assignments,
    list_machine_blackouts,
    list_machine_shifts,
    list_schedules,
    preview_schedule,
    set_machine_shift,
)


@pytest.fixture()
def floor(db: Database) -> Database:
    make_customer(db)
    make_item(db, weight_grams=500)
    make_plant(db)
    make_machine(db, programs="standard,whites_hot")
    make_machine(db, code="W-2", name="Washer 2", programs="standard")
    make_contract(db)
    receive_stock(db, ACTOR, "SHT-Q", 300, plant_code="NORTH")
    move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 150, plant_code="NORTH")
    for index, quantity in enumerate((60, 50, 40), start=1):
        create_batch(db, ACTOR, f"WB-{index}", "standard", plant_code="NORTH", capacity_grams=60000)
        add_batch_line(db, ACTOR, f"WB-{index}", "SHT-Q", quantity)
    return db


def test_shifts_and_blackouts(floor: Database) -> None:
    db = floor
    rows = set_machine_shift(db, ACTOR, "W-1", "mon,tue,wed,thu,fri", "06:00", "22:00")
    assert len(rows) == 5
    assert rows[0]["weekday_name"] == "mon"
    set_machine_shift(db, ACTOR, "W-1", "sat", "08:00", "12:00")
    assert len(list_machine_shifts(db, "W-1")) == 6
    with pytest.raises(ValidationError, match="overnight"):
        set_machine_shift(db, ACTOR, "W-1", "sun", "22:00", "06:00")
    blackout = add_machine_blackout(
        db, ACTOR, "W-1", "2027-02-01T10:00", "2027-02-01T12:00", reason="descale"
    )
    assert blackout["reason"] == "descale"
    assert len(list_machine_blackouts(db, "W-1")) == 1
    with pytest.raises(ValidationError, match="end after"):
        add_machine_blackout(db, ACTOR, "W-1", "2027-02-01T12:00", "2027-02-01T10:00")


def test_schedule_run_and_apply(floor: Database) -> None:
    db = floor
    set_machine_shift(db, ACTOR, "W-1", "mon,tue,wed,thu,fri,sat", "06:00", "22:00")
    preview = preview_schedule(db, "2027-02-01T06:00", "2027-02-02T22:00", plant_code="NORTH")
    assert len(preview.assignments) == 3
    assert preview.unscheduled == ()
    schedule = create_schedule(
        db, ACTOR, "SCH-1", "2027-02-01T06:00", "2027-02-02T22:00", plant_code="NORTH"
    )
    assert schedule["status"] == "draft"
    assert schedule["assigned_batches"] == 3
    assignments = list_assignments(db, "SCH-1")
    assert {a["batch_code"] for a in assignments} == {"WB-1", "WB-2", "WB-3"}
    assert all(a["late_minutes"] == 0 for a in assignments)
    applied = apply_schedule(db, ACTOR, "SCH-1")
    assert applied["status"] == "applied"
    for assignment in assignments:
        batch = get_batch(db, assignment["batch_code"])
        assert batch["machine_code"] == assignment["machine_code"]
        assert batch["plant_code"] == "NORTH"
    with pytest.raises(StateError, match="not draft"):
        apply_schedule(db, ACTOR, "SCH-1")
    assert [s["code"] for s in list_schedules(db, status="applied")] == ["SCH-1"]
    assert get_schedule(db, "SCH-1")["unscheduled_jobs"] == []


def test_due_time_comes_from_delivery_commitment(floor: Database) -> None:
    db = floor
    plan_delivery(db, ACTOR, "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, ACTOR, "D-1", "SHT-Q", "deliver", 100)
    schedule = create_schedule(db, ACTOR, "SCH-2", "2027-02-01T06:00", "2027-02-03T22:00")
    assignments = list_assignments(db, "SCH-2")
    assert assignments
    # Delivery on 2027-02-01: due that morning, so later batches are late
    # and the schedule says so instead of hiding it.
    assert all(a["due_at"].startswith("2027-02-01") for a in assignments)
    assert schedule["assigned_batches"] == 3


def test_planning_cli(cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_customer()
    cli.add_item()
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.ok(
        "machine",
        "add",
        "--code",
        "W-1",
        "--plant",
        "NORTH",
        "--name",
        "Washer",
        "--kind",
        "washer",
        "--capacity-grams",
        "120000",
        "--programs",
        "standard",
    )
    cli.ok(
        "calendar",
        "shift",
        "--machine",
        "W-1",
        "--weekdays",
        "mon,tue,wed,thu,fri",
        "--start",
        "06:00",
        "--end",
        "22:00",
    )
    cli.ok("calendar", "shifts", "--machine", "W-1")
    cli.ok(
        "calendar",
        "blackout",
        "--machine",
        "W-1",
        "--starts-at",
        "2027-02-01T12:00",
        "--ends-at",
        "2027-02-01T13:00",
        "--reason",
        "descale",
    )
    cli.ok("calendar", "blackouts", "--machine", "W-1")
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "100", "--plant", "NORTH")
    cli.ok(
        "stock",
        "move",
        "--item",
        "SHT-Q",
        "--from",
        "plant",
        "--to",
        "wash",
        "--quantity",
        "50",
        "--plant",
        "NORTH",
    )
    cli.ok(
        "wash",
        "create",
        "--code",
        "WB-1",
        "--program",
        "standard",
        "--plant",
        "NORTH",
        "--capacity-grams",
        "60000",
    )
    cli.ok("wash", "line", "WB-1", "--item", "SHT-Q", "--quantity", "50")
    cli.ok(
        "schedule",
        "preview",
        "--horizon-start",
        "2027-02-01T06:00",
        "--horizon-end",
        "2027-02-01T22:00",
        "--plant",
        "NORTH",
    )
    cli.ok(
        "schedule",
        "create",
        "--code",
        "SCH-1",
        "--horizon-start",
        "2027-02-01T06:00",
        "--horizon-end",
        "2027-02-01T22:00",
        "--plant",
        "NORTH",
    )
    cli.ok("schedule", "assignments", "SCH-1")
    assert "batch_code=WB-1" in capsys.readouterr().out
    cli.ok("schedule", "apply", "SCH-1")
    cli.ok("schedule", "list")
    cli.ok("schedule", "show", "SCH-1")
    cli.ok(
        "contract",
        "add",
        "--code",
        "C-1",
        "--customer",
        "HTL-01",
        "--starts",
        "2027-01-01",
        "--weekdays",
        "mon,thu",
    )
    cli.ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "80")
    cli.ok("contract", "activate", "C-1")
    assert (
        cli(
            "planning",
            "generate-deliveries",
            "--start",
            "2027-02-01",
            "--end",
            "2027-02-07",
            "--contract",
            "C-1",
            "--preview",
        )
        == 0
    )
    cli.ok(
        "planning",
        "generate-deliveries",
        "--start",
        "2027-02-01",
        "--end",
        "2027-02-07",
        "--contract",
        "C-1",
    )
    # Second run conflicts with the first: partial answer, exit 1.
    assert (
        cli(
            "planning",
            "generate-deliveries",
            "--start",
            "2027-02-01",
            "--end",
            "2027-02-07",
            "--contract",
            "C-1",
        )
        == 1
    )
    cli.ok("forecast", "par-advice", "--contract", "C-1")
