"""Trolley fleet: locations, capacity, loss, maintenance, census."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR
from linenloop import trolley_maintenance, trolley_reports, trolleys
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError
from supply_seed import seed_base, seed_trolley


def test_add_and_move(db: Database) -> None:
    seed_base(db)
    row = seed_trolley(db)
    assert row["status"] == "available"
    assert row["location_plant_code"] == "NORTH"
    row = trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "customer",
        "2027-02-01T08:00",
        150,
        97500,
        customer_code="HTL-01",
    )
    assert row["status"] == "at_customer"
    assert row["location_customer_code"] == "HTL-01"
    assert row["location_plant_code"] is None
    row = trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "vehicle",
        "2027-02-03T08:00",
        0,
        0,
        vehicle_code="VAN-1",
    )
    assert row["status"] == "in_transit"
    history = trolleys.list_movements(db, "TRL-1")
    assert [entry["to_kind"] for entry in history] == ["plant", "customer", "vehicle"]
    assert history[1]["load_pieces"] == 150
    assert [r["code"] for r in trolleys.list_trolleys(db, customer_code="HTL-01")] == []


def test_move_guards(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    with pytest.raises(ConflictError, match="exceed trolley TRL-1 capacity 200"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "customer",
            "2027-02-01T08:00",
            201,
            0,
            customer_code="HTL-01",
        )
    with pytest.raises(ConflictError, match="grams exceed"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "customer",
            "2027-02-01T08:00",
            0,
            300001,
            customer_code="HTL-01",
        )
    with pytest.raises(ConflictError, match="exactly the customer reference"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "customer",
            "2027-02-01T08:00",
            0,
            0,
            plant_code="NORTH",
        )
    trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "customer",
        "2027-02-01T08:00",
        0,
        0,
        customer_code="HTL-01",
    )
    with pytest.raises(ConflictError, match="precede the trolley's last sighting"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "plant",
            "2027-01-01T08:00",
            0,
            0,
            plant_code="NORTH",
        )


def test_book_value_arithmetic(db: Database) -> None:
    seed_base(db)
    trolley = seed_trolley(db)  # 45000c, 2026-01-15, 60 months
    assert trolleys.book_value_cents(trolley, date(2026, 1, 15)) == 45000
    # 12 whole months elapsed by 2027-01-15: 48/60 of cost remains.
    assert trolleys.book_value_cents(trolley, date(2027, 1, 15)) == 36000
    # Day-of-month not reached: still 11 months.
    assert trolleys.book_value_cents(trolley, date(2027, 1, 14)) == 45000 * 49 // 60
    assert trolleys.book_value_cents(trolley, date(2031, 1, 15)) == 0
    assert trolleys.book_value_cents(trolley, date(2040, 1, 15)) == 0


def test_loss_found_and_write_off(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    seed_trolley(db, "TRL-2", name="Cage 2")
    trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "customer",
        "2027-02-01T08:00",
        0,
        0,
        customer_code="HTL-01",
    )
    with pytest.raises(StateError, match="write-off needs lost"):
        trolley_maintenance.advance_trolley(
            db, ACTOR, "TRL-1", "write_off", "2027-03-01T09:00", reason="gone"
        )
    row = trolley_maintenance.advance_trolley(
        db,
        ACTOR,
        "TRL-1",
        "lost",
        "2027-03-01T09:00",
        reason="not returned after three chases",
    )
    assert row["status"] == "lost"
    assert row["location_kind"] == "unknown"
    assert row["location_customer_code"] is None
    with pytest.raises(StateError, match="cannot move"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "plant",
            "2027-03-02T09:00",
            0,
            0,
            plant_code="NORTH",
        )
    with pytest.raises(ConflictError, match="states its condition"):
        trolley_maintenance.advance_trolley(
            db, ACTOR, "TRL-1", "found", "2027-03-05T09:00", plant_code="NORTH"
        )
    row = trolley_maintenance.advance_trolley(
        db,
        ACTOR,
        "TRL-1",
        "found",
        "2027-03-05T09:00",
        plant_code="NORTH",
        condition="worn",
    )
    assert row["status"] == "available"
    assert row["condition"] == "worn"
    # TRL-2 is lost and written off at book value on 2027-01-15.
    trolley_maintenance.advance_trolley(
        db, ACTOR, "TRL-2", "lost", "2027-01-10T09:00", reason="vanished"
    )
    row = trolley_maintenance.advance_trolley(
        db, ACTOR, "TRL-2", "write_off", "2027-01-15T09:00", reason="unrecovered"
    )
    assert row["status"] == "retired"
    assert row["writeoff_cents"] == 36000


def test_damaged_trolley_moves_only_to_plant(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    trolley_maintenance.advance_trolley(
        db, ACTOR, "TRL-1", "lost", "2026-06-01T09:00", reason="missing"
    )
    trolley_maintenance.advance_trolley(
        db,
        ACTOR,
        "TRL-1",
        "found",
        "2026-06-10T09:00",
        plant_code="NORTH",
        condition="damaged",
    )
    with pytest.raises(ConflictError, match="damaged; it moves to a plant"):
        trolleys.move_trolley(
            db,
            ACTOR,
            "TRL-1",
            "customer",
            "2026-06-11T09:00",
            0,
            0,
            customer_code="HTL-01",
        )
    row = trolleys.move_trolley(
        db, ACTOR, "TRL-1", "plant", "2026-06-11T09:00", 0, 0, plant_code="SOUTH"
    )
    assert row["location_plant_code"] == "SOUTH"


def test_maintenance_flow(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    job = trolley_maintenance.schedule_maintenance(
        db, ACTOR, "MNT-1", "TRL-1", "service", "2027-02-05"
    )
    assert job["status"] == "scheduled"
    with pytest.raises(ConflictError, match="already has open maintenance MNT-1"):
        trolley_maintenance.schedule_maintenance(
            db, ACTOR, "MNT-2", "TRL-1", "repair", "2027-02-06"
        )
    with pytest.raises(ConflictError, match="before its scheduled date"):
        trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-1", "start", "2027-02-01")
    trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-1", "start", "2027-02-05")
    assert trolleys.get_trolley(db, "TRL-1")["status"] == "maintenance"
    with pytest.raises(ConflictError, match="states its cost"):
        trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-1", "complete", "2027-02-06")
    job = trolley_maintenance.advance_maintenance(
        db,
        ACTOR,
        "MNT-1",
        "complete",
        "2027-02-06",
        cost_cents=7500,
        condition_after="good",
    )
    assert job["status"] == "completed"
    assert job["cost_cents"] == 7500
    trolley = trolleys.get_trolley(db, "TRL-1")
    assert trolley["status"] == "available"
    assert trolley["last_service_on"] == "2027-02-06"
    # Inspection stamps its own date and does not reset the service clock.
    trolley_maintenance.schedule_maintenance(
        db, ACTOR, "MNT-2", "TRL-1", "inspection", "2027-03-01"
    )
    trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-2", "start", "2027-03-01")
    trolley_maintenance.advance_maintenance(
        db,
        ACTOR,
        "MNT-2",
        "complete",
        "2027-03-01",
        cost_cents=0,
        condition_after="worn",
    )
    trolley = trolleys.get_trolley(db, "TRL-1")
    assert trolley["last_inspection_on"] == "2027-03-01"
    assert trolley["last_service_on"] == "2027-02-06"
    assert trolley["condition"] == "worn"
    assert [
        row["code"] for row in trolley_maintenance.list_maintenance(db, trolley_code="TRL-1")
    ] == ["MNT-1", "MNT-2"]


def test_maintenance_needs_trolley_at_plant(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    trolley_maintenance.schedule_maintenance(db, ACTOR, "MNT-1", "TRL-1", "repair", "2027-02-05")
    trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "customer",
        "2027-02-01T08:00",
        0,
        0,
        customer_code="HTL-01",
    )
    with pytest.raises(ConflictError, match="maintenance starts at a plant"):
        trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-1", "start", "2027-02-05")
    job = trolley_maintenance.advance_maintenance(db, ACTOR, "MNT-1", "cancel", "2027-02-05")
    assert job["status"] == "cancelled"


def test_census_and_overdue(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    seed_trolley(db, "TRL-2", kind="trolley", name="Trolley 2")
    seed_trolley(db, "TRL-3", name="Cage 3")
    trolleys.move_trolley(
        db,
        ACTOR,
        "TRL-1",
        "customer",
        "2027-02-01T08:00",
        0,
        0,
        customer_code="HTL-01",
    )
    trolley_maintenance.advance_trolley(
        db, ACTOR, "TRL-3", "lost", "2027-02-02T09:00", reason="missing"
    )
    census = trolley_reports.census(db, "2027-02-15")
    assert census["total"] == 3
    assert census["by_status"] == {"at_customer": 1, "available": 1, "lost": 1}
    assert census["by_kind"] == {"cage": 2, "trolley": 1}
    # 13 months elapsed: each trolley is worth 45000*47//60 = 35250.
    assert census["book_value_cents"] == 3 * 35250
    assert census["lost_book_value_cents"] == 35250
    # Last service was acquisition (2026-01-15), interval 90 days:
    # both non-lost trolleys are due.
    assert {row["code"] for row in census["maintenance_due"]} == {"TRL-1", "TRL-2"}
    overdue = trolley_reports.overdue(db, "2027-02-20T08:00", 14)
    assert [row["code"] for row in overdue] == ["TRL-1", "TRL-3"]
    assert overdue[0]["days_out"] == 19
    assert overdue[0]["location"] == "HTL-01"
    assert overdue[1]["status"] == "lost"
    assert trolley_reports.overdue(db, "2027-02-10T08:00", 14) == [
        row
        for row in trolley_reports.overdue(db, "2027-02-10T08:00", 14)
        if row["status"] == "lost"
    ]
