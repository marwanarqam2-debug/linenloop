"""Roster assignment gate: training, licence, leave, hours rules, pay."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import leave, roster, staff, training
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    staff.add_staff(
        db,
        ACTOR,
        "DRV-1",
        "Dana",
        "driver",
        plant_code="NORTH",
        licence_class="C",
        licence_expires_on="2028-01-01",
        medical_expires_on="2028-01-01",
        hourly_rate_cents=1800,
        weekly_contract_minutes=2400,
    )
    training.add_course(db, ACTOR, "SAFE-DRIVE", "Safe driving", 365, "driver")
    training.record_training(db, ACTOR, "DRV-1", "SAFE-DRIVE", "2026-12-01")


def test_assign_confirm_and_hours_with_overtime(db: Database, seeded: None) -> None:
    for index in range(6):
        code = f"SH-{index}"
        roster.assign_shift(
            db,
            ACTOR,
            code,
            "DRV-1",
            "driver",
            f"2027-01-0{4 + index}T06:00",
            f"2027-01-0{4 + index}T15:00",
            60,
        )
        roster.set_shift_status(db, ACTOR, code, "confirmed")
    shift = roster.get_shift(db, "SH-0")
    assert shift["paid_minutes"] == 480
    assert shift["plant_code"] == "NORTH"
    summary = roster.hours_summary(db, "2027-01-04", "2027-01-10")
    assert len(summary) == 1
    row = summary[0]
    assert row["paid_minutes"] == 6 * 480
    assert row["contract_minutes"] == 2400
    assert row["overtime_minutes"] == 480
    # 8h overtime at 18.00/h time-and-a-half = 216.00.
    assert row["overtime_cost_cents"] == 21600
    coverage = roster.coverage(db, "2027-01-04", "NORTH")
    assert coverage == [{"plant_code": "NORTH", "role": "driver", "people": 1, "paid_minutes": 480}]


def test_assignment_refuses_expired_training_and_licence(db: Database, seeded: None) -> None:
    with pytest.raises(ConflictError, match="SAFE-DRIVE expired"):
        roster.assign_shift(
            db, ACTOR, "SH-X", "DRV-1", "driver", "2028-06-01T06:00", "2028-06-01T14:00"
        )
    staff.add_staff(
        db,
        ACTOR,
        "DRV-2",
        "Dev",
        "driver",
        licence_class="C",
        licence_expires_on="2027-01-01",
        medical_expires_on="2027-01-01",
    )
    training.record_training(db, ACTOR, "DRV-2", "SAFE-DRIVE", "2026-12-01")
    with pytest.raises(ConflictError, match="licence expired"):
        roster.assign_shift(
            db, ACTOR, "SH-Y", "DRV-2", "driver", "2027-02-01T06:00", "2027-02-01T14:00"
        )


def test_assignment_refuses_leave_overlap_and_rest(db: Database, seeded: None) -> None:
    record = leave.request_leave(db, ACTOR, "DRV-1", "annual", "2027-02-01", "2027-02-05")
    leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    with pytest.raises(ConflictError, match="approved annual leave"):
        roster.assign_shift(
            db, ACTOR, "SH-L", "DRV-1", "driver", "2027-02-03T06:00", "2027-02-03T14:00"
        )
    roster.assign_shift(
        db, ACTOR, "SH-1", "DRV-1", "driver", "2027-03-01T06:00", "2027-03-01T14:00"
    )
    with pytest.raises(ConflictError, match="overlaps"):
        roster.assign_shift(
            db, ACTOR, "SH-2", "DRV-1", "driver", "2027-03-01T12:00", "2027-03-01T20:00"
        )
    with pytest.raises(ConflictError, match="rest"):
        roster.assign_shift(
            db, ACTOR, "SH-3", "DRV-1", "driver", "2027-03-01T22:00", "2027-03-02T02:00", 0
        )


def test_shift_status_transitions(db: Database, seeded: None) -> None:
    roster.assign_shift(
        db, ACTOR, "SH-1", "DRV-1", "driver", "2027-03-01T06:00", "2027-03-01T14:00"
    )
    with pytest.raises(StateError, match="cannot move"):
        roster.set_shift_status(db, ACTOR, "SH-1", "completed")
    roster.set_shift_status(db, ACTOR, "SH-1", "confirmed")
    done = roster.set_shift_status(db, ACTOR, "SH-1", "completed")
    assert done["status"] == "completed"
    assert [s["code"] for s in roster.list_shifts(db, status="completed")] == ["SH-1"]


def test_roster_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.ok(
        "staff",
        "add",
        "--code",
        "WSH-1",
        "--name",
        "Wren",
        "--role",
        "washer_operator",
        "--plant",
        "NORTH",
        "--hourly-rate",
        "15.00",
    )
    cli.ok(
        "roster",
        "assign",
        "--code",
        "SH-1",
        "--staff",
        "WSH-1",
        "--role",
        "washer_operator",
        "--starts",
        "2027-01-04T06:00",
        "--ends",
        "2027-01-04T14:00",
    )
    cli.ok("roster", "confirm", "SH-1")
    cli.ok("roster", "list", "--staff", "WSH-1")
    cli.ok("roster", "coverage", "--on", "2027-01-04")
    cli.ok("roster", "hours", "--period-start", "2027-01-04", "--period-end", "2027-01-10")
    cli.ok("roster", "complete", "SH-1")
