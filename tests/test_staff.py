"""Staff registry rules: roles, licences, leaving, credential expiry."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import staff
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def _driver(db: Database, code: str = "DRV-1", **kwargs: object) -> None:
    kwargs.setdefault("licence_class", "C")
    kwargs.setdefault("licence_expires_on", "2028-01-01")
    kwargs.setdefault("medical_expires_on", "2027-06-01")
    staff.add_staff(db, ACTOR, code, "Dana Driver", "driver", **kwargs)  # type: ignore[arg-type]


def test_add_and_list_staff_by_role_and_plant(db: Database) -> None:
    make_plant(db)
    _driver(db, plant_code="NORTH", hourly_rate_cents=1800)
    staff.add_staff(db, ACTOR, "WSH-1", "Wren Washer", "washer_operator", plant_code="NORTH")
    assert [row["code"] for row in staff.list_staff(db, role="driver")] == ["DRV-1"]
    assert staff.get_staff(db, "DRV-1")["plant_code"] == "NORTH"
    assert len(staff.list_staff(db, plant_code="NORTH")) == 2
    assert staff.list_staff(db, plant_code="SOUTH") == []


def test_driver_needs_licence_class_and_expiry(db: Database) -> None:
    with pytest.raises(ValidationError, match="licence class"):
        staff.add_staff(db, ACTOR, "DRV-1", "Dana", "driver")
    with pytest.raises(ValidationError, match="expiry"):
        staff.add_staff(db, ACTOR, "DRV-1", "Dana", "driver", licence_class="C")
    with pytest.raises(ValidationError, match="role"):
        staff.add_staff(db, ACTOR, "X-1", "X", "pilot")
    with pytest.raises(ConflictError, match="already exists"):
        _driver(db)
        _driver(db)


def test_credential_problems_name_each_expired_document(db: Database) -> None:
    _driver(db)
    member = staff.get_staff(db, "DRV-1")
    assert staff.credential_problems(member, date(2027, 1, 1)) == []
    problems = staff.credential_problems(member, date(2028, 2, 1))
    assert any("licence expired" in problem for problem in problems)
    assert any("medical" in problem for problem in problems)
    staff.add_staff(db, ACTOR, "OFF-1", "Olive Office", "office")
    assert staff.credential_problems(staff.get_staff(db, "OFF-1"), date(2028, 2, 1)) == []


def test_renew_licence_must_extend_expiry(db: Database) -> None:
    _driver(db)
    with pytest.raises(ValidationError, match="after the current"):
        staff.renew_licence(db, ACTOR, "DRV-1", "2027-01-01")
    renewed = staff.renew_licence(db, ACTOR, "DRV-1", "2030-01-01", "2029-01-01")
    assert renewed["licence_expires_on"] == "2030-01-01"
    assert renewed["medical_expires_on"] == "2029-01-01"
    staff.add_staff(db, ACTOR, "OFF-1", "Olive", "office")
    with pytest.raises(StateError, match="no licence"):
        staff.renew_licence(db, ACTOR, "OFF-1", "2030-01-01")


def test_expiring_credentials_window_and_order(db: Database) -> None:
    _driver(db)
    _driver(
        db,
        "DRV-2",
        licence_expires_on="2027-02-01",
        medical_expires_on="2027-01-20",
    )
    rows = staff.expiring_credentials(db, "2027-01-01", within_days=60)
    assert [(row["staff_code"], row["credential"], row["days_left"]) for row in rows] == [
        ("DRV-2", "medical", 19),
        ("DRV-2", "licence", 31),
    ]
    assert staff.expiring_credentials(db, "2027-01-01", within_days=0) == []


def test_leaving_blocked_by_future_shifts(db: Database) -> None:
    _driver(db, started_on="2026-01-01")
    member = staff.get_staff(db, "DRV-1")
    # Raw insert: the roster domain does not exist yet in this slice, and
    # the guard must hold against shifts however they were created.
    with db.write():
        db.execute(
            "INSERT INTO roster_shifts (code, staff_id, role, starts_at, ends_at, created_at)"
            " VALUES ('SH-1', ?, 'driver', '2999-01-01T06:00', '2999-01-01T14:00', '2026-12-24')",
            (member["id"],),
        )
    with pytest.raises(ConflictError, match="future roster"):
        staff.set_staff_status(db, ACTOR, "DRV-1", "left", ended_on="2027-01-01")
    with db.write():
        db.execute("UPDATE roster_shifts SET status = 'cancelled'")
    left = staff.set_staff_status(db, ACTOR, "DRV-1", "left", ended_on="2027-01-01")
    assert left["ended_on"] == "2027-01-01"
    with pytest.raises(StateError, match="cannot move"):
        staff.set_staff_status(db, ACTOR, "DRV-1", "active")


def test_headcount_costs_contracted_minutes(db: Database) -> None:
    make_plant(db)
    _driver(db, plant_code="NORTH", hourly_rate_cents=1800, weekly_contract_minutes=2400)
    staff.add_staff(
        db,
        ACTOR,
        "WSH-1",
        "Wren",
        "washer_operator",
        plant_code="NORTH",
        hourly_rate_cents=1500,
        weekly_contract_minutes=1200,
    )
    rows = {(row["plant_code"], row["role"]): row for row in staff.headcount(db)}
    assert rows[("NORTH", "driver")]["weekly_cost_cents"] == 1800 * 40
    assert rows[("NORTH", "washer_operator")]["weekly_minutes"] == 1200


def test_staff_cli_round_trip(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok(
        "staff",
        "add",
        "--code",
        "DRV-1",
        "--name",
        "Dana",
        "--role",
        "driver",
        "--plant",
        "NORTH",
        "--hourly-rate",
        "18.00",
        "--licence-class",
        "C",
        "--licence-expires",
        "2027-02-01",
        "--medical-expires",
        "2027-03-01",
    )
    cli.ok("staff", "list", "--role", "driver")
    cli.ok("staff", "show", "DRV-1")
    # Expiry inside the window is the negative answer: exit 1.
    assert cli("staff", "expiring", "--as-of", "2027-01-01", "--within-days", "60") == 1
    cli.ok("staff", "renew-licence", "DRV-1", "--licence-expires", "2030-02-01")
    cli.ok("staff", "headcount")
    cli.ok("staff", "suspend", "DRV-1")
    cli.ok("staff", "activate", "DRV-1")
