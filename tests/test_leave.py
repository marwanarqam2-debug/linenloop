"""Leave: weekday counting, overlap, allowance gate, absence calendar."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, Cli
from linenloop import leave, staff
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def member(db: Database) -> None:
    staff.add_staff(db, ACTOR, "WSH-1", "Wren", "washer_operator", annual_leave_days=10)


def test_weekday_count_skips_weekends() -> None:
    # 2027-01-01 is a Friday; Fri..Mon spans two weekdays.
    assert leave.weekday_count(date(2027, 1, 1), date(2027, 1, 4)) == 2
    assert leave.weekday_count(date(2027, 1, 4), date(2027, 1, 8)) == 5
    assert leave.weekday_count(date(2027, 1, 2), date(2027, 1, 3)) == 0
    with pytest.raises(ValidationError, match="before"):
        leave.weekday_count(date(2027, 1, 8), date(2027, 1, 4))


def test_request_decide_and_balance(db: Database, member: None) -> None:
    record = leave.request_leave(db, ACTOR, "WSH-1", "annual", "2027-02-01", "2027-02-05")
    assert record["weekdays"] == 5
    assert record["status"] == "requested"
    approved = leave.decide_leave(db, "pat", int(record["id"]), "approved")
    assert approved["decided_by"] == "pat"
    balance = leave.leave_balance(db, "WSH-1", 2027)
    assert balance == {
        "staff_code": "WSH-1",
        "year": 2027,
        "allowance_days": 10,
        "taken_days": 5,
        "remaining_days": 5,
    }
    with pytest.raises(StateError, match="already approved"):
        leave.decide_leave(db, "pat", int(record["id"]), "approved")


def test_overlapping_request_refused(db: Database, member: None) -> None:
    leave.request_leave(db, ACTOR, "WSH-1", "annual", "2027-02-01", "2027-02-05")
    with pytest.raises(ConflictError, match="overlapping"):
        leave.request_leave(db, ACTOR, "WSH-1", "sick", "2027-02-05", "2027-02-06")
    # A rejected request frees the dates again.
    record = leave.list_leave(db, "WSH-1")[0]
    leave.decide_leave(db, ACTOR, int(record["id"]), "rejected")
    again = leave.request_leave(db, ACTOR, "WSH-1", "sick", "2027-02-05", "2027-02-06")
    assert again["kind"] == "sick"


def test_approval_cannot_exceed_allowance(db: Database, member: None) -> None:
    record = leave.request_leave(db, ACTOR, "WSH-1", "annual", "2027-02-01", "2027-02-19")
    assert record["weekdays"] == 15
    with pytest.raises(ConflictError, match="exceeds the remaining"):
        leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    # Sick leave is recorded without consuming allowance.
    sick = leave.request_leave(db, ACTOR, "WSH-1", "sick", "2027-03-01", "2027-03-31")
    leave.decide_leave(db, ACTOR, int(sick["id"]), "approved")
    assert leave.leave_balance(db, "WSH-1", 2027)["taken_days"] == 0


def test_absence_calendar_and_leave_on(db: Database, member: None) -> None:
    record = leave.request_leave(db, ACTOR, "WSH-1", "annual", "2027-02-01", "2027-02-05")
    assert leave.absence_calendar(db, "2027-02-01", "2027-02-28") == []
    leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    rows = leave.absence_calendar(db, "2027-02-03", "2027-02-28")
    assert [row["staff_code"] for row in rows] == ["WSH-1"]
    staff_id = int(staff.get_staff(db, "WSH-1")["id"])
    assert leave.leave_on(db, staff_id, date(2027, 2, 3)) is not None
    assert leave.leave_on(db, staff_id, date(2027, 2, 8)) is None
    with pytest.raises(ValidationError, match="window end"):
        leave.absence_calendar(db, "2027-02-28", "2027-02-01")


def test_leave_cli(cli: Cli) -> None:
    cli.ok(
        "staff",
        "add",
        "--code",
        "WSH-1",
        "--name",
        "Wren",
        "--role",
        "washer_operator",
        "--leave-days",
        "10",
    )
    cli.ok(
        "leave",
        "request",
        "--staff",
        "WSH-1",
        "--kind",
        "annual",
        "--starts",
        "2027-02-01",
        "--ends",
        "2027-02-05",
    )
    cli.ok("leave", "list", "--staff", "WSH-1")
    cli.ok("leave", "approve", "1")
    cli.ok("leave", "balance", "--staff", "WSH-1", "--year", "2027")
    cli.ok("leave", "calendar", "--starts", "2027-02-01", "--ends", "2027-02-28")
    assert cli("leave", "approve", "1") == 2
