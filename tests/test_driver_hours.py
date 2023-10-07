"""Driver shifts and working-time compliance rules."""

from __future__ import annotations

import pytest

from linenloop import driver_hours as dh
from linenloop import driver_hours_reports as dhr
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.routes import create_route
from linenloop.staff import add_staff
from linenloop.vehicles import add_vehicle

ACTOR = "sam"


def shift(db: Database, code: str, driver: str, starts: str, ends: str, **kwargs: object) -> Row:
    return dh.record_shift(db, ACTOR, code, driver, starts, ends, **kwargs)  # type: ignore[arg-type]


def jo_monday(db: Database) -> Row:
    """Jo's 06:00-14:00 Monday shift with a 45-minute break."""
    return shift(
        db,
        "S-1",
        "Jo",
        "2027-02-01T06:00",
        "2027-02-01T14:00",
        break_minutes=45,
        other_work_minutes=60,
    )


def test_record_shift_derives_driving(db: Database) -> None:
    row = jo_monday(db)
    assert row["duty_minutes"] == 480
    # Unspecified driving is the rest of the duty.
    assert row["driving_minutes"] == 375
    assert row["status"] == "recorded"
    with pytest.raises(ConflictError):
        dh.record_shift(db, ACTOR, "S-1", "Jo", "2027-02-02T06:00", "2027-02-02T10:00")
    with pytest.raises(ValidationError):
        dh.record_shift(db, ACTOR, "S-2", "Jo", "2027-02-01T14:00", "2027-02-01T06:00")
    with pytest.raises(ValidationError):  # parts exceed duty
        dh.record_shift(
            db,
            ACTOR,
            "S-2",
            "Jo",
            "2027-02-02T06:00",
            "2027-02-02T10:00",
            break_minutes=60,
            driving_minutes=300,
        )


def test_overlapping_shifts_refused_per_driver(db: Database) -> None:
    shift(db, "S-1", "Jo", "2027-02-01T06:00", "2027-02-01T14:00", break_minutes=45)
    with pytest.raises(ConflictError):
        shift(db, "S-2", "Jo", "2027-02-01T13:00", "2027-02-01T18:00")
    # Another driver, and a shift starting exactly at the end, are fine.
    shift(db, "S-3", "Ana", "2027-02-01T13:00", "2027-02-01T18:00", break_minutes=45)
    shift(db, "S-4", "Jo", "2027-02-01T14:00", "2027-02-01T16:00")
    assert [s["code"] for s in dh.list_shifts(db, driver="Jo")] == ["S-1", "S-4"]


def test_void_shift_excluded_from_reports(db: Database) -> None:
    shift(db, "S-1", "Jo", "2027-02-01T06:00", "2027-02-01T20:00", break_minutes=45)
    assert dhr.violations(db, "2027-02-01", "2027-02-28")
    voided = dh.void_shift(db, ACTOR, "S-1", "entered twice")
    assert voided["status"] == "void"
    assert dhr.violations(db, "2027-02-01", "2027-02-28") == []
    with pytest.raises(StateError):
        dh.void_shift(db, ACTOR, "S-1")


def test_route_shift_uses_route_driver_and_staff_link(db: Database) -> None:
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", capacity_grams=800000, capacity_pieces=2000)
    add_staff(
        db, ACTOR, "DRV-1", "Jo", "driver", licence_class="C", licence_expires_on="2028-01-01"
    )
    create_route(db, ACTOR, "R-1", "Monday", "2027-02-01", "VAN-1", driver="Jo")
    row = dh.record_route_shift(
        db, ACTOR, "S-1", "R-1", "2027-02-01T06:00", "2027-02-01T13:00", break_minutes=45
    )
    assert row["driver"] == "Jo"
    assert row["staff_code"] == "DRV-1"
    assert row["route_code"] == "R-1"
    create_route(db, ACTOR, "R-2", "Tuesday", "2027-02-02", "VAN-1")
    with pytest.raises(StateError):  # route names no driver
        dh.record_route_shift(db, ACTOR, "S-2", "R-2", "2027-02-02T06:00", "2027-02-02T10:00")
    with pytest.raises(ValidationError):  # wrong day for the route
        dh.record_route_shift(db, ACTOR, "S-3", "R-1", "2027-02-03T06:00", "2027-02-03T10:00")


def test_daily_driving_duty_and_break_violations(db: Database) -> None:
    # 14h duty, 45 break: driving 795 > 540, duty 840 > 780.
    shift(db, "S-1", "Jo", "2027-02-01T05:00", "2027-02-01T19:00", break_minutes=45)
    # 6h driving with only a 30-minute break.
    shift(db, "S-2", "Ana", "2027-02-01T06:00", "2027-02-01T12:30", break_minutes=30)
    rows = dhr.violations(db, "2027-02-01", "2027-02-28")
    by_rule = {(r["driver"], r["rule"]): r for r in rows}
    assert by_rule[("Jo", "max_daily_driving")]["measured_minutes"] == 795
    assert by_rule[("Jo", "max_daily_driving")]["excess_minutes"] == 255
    assert by_rule[("Jo", "max_duty")]["measured_minutes"] == 840
    assert by_rule[("Jo", "max_duty")]["shift_code"] == "S-1"
    assert ("Jo", "break_after_driving") not in by_rule
    assert by_rule[("Ana", "break_after_driving")]["measured_minutes"] == 30
    assert by_rule[("Ana", "break_after_driving")]["limit_minutes"] == 45
    assert len(rows) == 3


def test_min_daily_rest_violation_and_rest_requirement(db: Database) -> None:
    shift(db, "S-1", "Jo", "2027-02-01T06:00", "2027-02-01T14:00", break_minutes=45)
    # Back at 22:00 the same day: 480 minutes rest, under the 660 floor.
    shift(db, "S-2", "Jo", "2027-02-01T22:00", "2027-02-02T02:00")
    rows = [
        r for r in dhr.violations(db, "2027-02-01", "2027-02-28") if r["rule"] == "min_daily_rest"
    ]
    assert len(rows) == 1
    assert rows[0]["measured_minutes"] == 480
    assert rows[0]["excess_minutes"] == 180
    rest = dhr.rest_requirement(db, "Jo", "2027-02-02T08:00")
    assert rest["last_shift_code"] == "S-2"
    assert rest["earliest_next_start"] == "2027-02-02T13:00"
    assert rest["rest_remaining_minutes"] == 300
    assert rest["may_start"] is False
    assert dhr.rest_requirement(db, "Jo", "2027-02-02T13:00")["may_start"] is True
    assert dhr.rest_requirement(db, "Nobody", "2027-02-02T08:00")["may_start"] is True


def test_weekly_driving_rolling_window(db: Database) -> None:
    # Seven days of 500 driving minutes: daily legal, weekly 3500 > 3360.
    for index in range(7):
        day = f"2027-02-{index + 1:02d}"
        shift(
            db,
            f"S-{index}",
            "Jo",
            f"{day}T06:00",
            f"{day}T15:05",
            break_minutes=45,
            driving_minutes=500,
        )
    rows = [
        r
        for r in dhr.violations(db, "2027-02-01", "2027-02-28")
        if r["rule"] == "max_weekly_driving"
    ]
    assert len(rows) == 1
    assert rows[0]["on"] == "2027-02-07"
    assert rows[0]["measured_minutes"] == 3500
    assert rows[0]["excess_minutes"] == 140


def test_hours_summary(db: Database) -> None:
    jo_monday(db)
    shift(db, "S-2", "Jo", "2027-02-02T06:00", "2027-02-02T12:00", break_minutes=45)
    shift(db, "S-3", "Ana", "2027-02-01T06:00", "2027-02-01T10:00")
    rows = dhr.hours_summary(db, "2027-02-01", "2027-02-28")
    assert [r["driver"] for r in rows] == ["Ana", "Jo"]
    jo = rows[1]
    assert jo["shifts"] == 2
    assert jo["days_worked"] == 2
    assert jo["driving_minutes"] == 375 + 315
    assert jo["other_work_minutes"] == 60
    assert jo["break_minutes"] == 90
    assert jo["duty_minutes"] == 840
    assert dhr.hours_summary(db, "2027-03-01", "2027-03-31") == []
