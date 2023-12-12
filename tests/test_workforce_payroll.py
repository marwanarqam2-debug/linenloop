"""Payroll preparation: exact gross cents, hashed exports, no tax."""

from __future__ import annotations

import hashlib

import pytest

from conftest import ACTOR
from linenloop import payroll_export
from linenloop import payroll_prep as payroll
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from workforce_seed import make_staff, roster_shift, seed_plant_staff

START, END = "2027-03-01", "2027-03-07"


@pytest.fixture()
def seeded(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    make_staff(db, "WSH-2", hourly_rate_cents=1200)
    # WSH-1: Mon-Sat 06:00-14:00 less breaks = 6 x 450 = 2700 paid
    # minutes against a 2400 contract; Saturday earns the allowance.
    for index, day in enumerate(range(1, 7)):
        roster_shift(db, f"R1-{index}", "WSH-1", f"2027-03-0{day}T06:00", f"2027-03-0{day}T14:00")
    # WSH-2: one night shift, 450 paid minutes.
    roster_shift(db, "R2-0", "WSH-2", "2027-03-01T22:00", "2027-03-02T06:00")


def _prepare(db: Database, code: str = "PAY-1") -> dict:
    return payroll.prepare_run(
        db, ACTOR, code, START, END, night_allowance_cents=500, weekend_allowance_cents=1000
    )


def test_preview_exact_lines_and_totals(db: Database, seeded: None) -> None:
    preview = payroll.preview_payroll(
        db, START, END, night_allowance_cents=500, weekend_allowance_cents=1000
    )
    lines = {line["staff_code"]: line for line in preview["lines"]}
    one = lines["WSH-1"]
    assert (one["shifts"], one["paid_minutes"], one["contract_minutes"]) == (6, 2700, 2400)
    assert one["overtime_minutes"] == 300 and one["weekend_shifts"] == 1
    assert one["night_shifts"] == 0
    # Base 2700x2000/60, premium 300x2000x50%/60, one weekend allowance.
    assert (one["base_cents"], one["premium_cents"], one["allowance_cents"]) == (90000, 5000, 1000)
    assert one["gross_cents"] == 96000
    two = lines["WSH-2"]
    assert two["night_shifts"] == 1 and two["overtime_minutes"] == 0
    assert (two["base_cents"], two["allowance_cents"], two["gross_cents"]) == (9000, 500, 9500)
    assert preview["staff_count"] == 2 and preview["paid_minutes"] == 3150
    assert preview["gross_cents"] == 105500
    assert payroll.list_runs(db) == []  # preview writes nothing


def test_prepare_persists_and_blocks_overlap(db: Database, seeded: None) -> None:
    run = _prepare(db)
    assert run["status"] == "draft" and run["gross_cents"] == 105500
    assert len(payroll.list_lines(db, "PAY-1")) == 2
    with pytest.raises(StateError, match="already covers"):
        payroll.prepare_run(db, ACTOR, "PAY-2", "2027-03-07", "2027-03-13")
    payroll.set_run_status(db, ACTOR, "PAY-1", "cancelled")
    assert payroll.prepare_run(db, ACTOR, "PAY-2", START, END)["status"] == "draft"


def test_empty_period_refused(db: Database, seeded: None) -> None:
    with pytest.raises(ValidationError, match="no confirmed or completed shifts"):
        payroll.prepare_run(db, ACTOR, "PAY-X", "2027-05-03", "2027-05-09")


def test_planned_shifts_do_not_pay(db: Database, seeded: None) -> None:
    roster_shift(db, "R9", "WSH-2", "2027-03-04T06:00", "2027-03-04T14:00", status="planned")
    preview = payroll.preview_payroll(db, START, END)
    assert preview["paid_minutes"] == 3150


def test_finalise_export_verify_csv(db: Database, seeded: None) -> None:
    _prepare(db)
    with pytest.raises(StateError, match="finalise it before export"):
        payroll_export.export_run(db, ACTOR, "PAY-1")
    payroll.set_run_status(db, ACTOR, "PAY-1", "finalised")
    exported = payroll_export.export_run(db, ACTOR, "PAY-1", "csv")
    expected = (
        "linenloop-payroll,PAY-1,2027-03-01,2027-03-07\n"
        "staff_code,name,role,shifts,paid_minutes,contract_minutes,overtime_minutes,"
        "hourly_rate_cents,night_shifts,weekend_shifts,base_cents,premium_cents,"
        "allowance_cents,gross_cents\n"
        "WSH-1,Wsh-1,washer_operator,6,2700,2400,300,2000,0,1,90000,5000,1000,96000\n"
        "WSH-2,Wsh-2,washer_operator,1,450,2400,0,1200,1,0,9000,0,500,9500\n"
        "TOTAL,,,7,3150,,300,,,,99000,5000,1500,105500\n"
    )
    assert exported["export_body"] == expected
    assert exported["export_hash"] == hashlib.sha256(expected.encode()).hexdigest()
    assert exported["status"] == "exported"
    # Re-export is byte-identical; verification agrees.
    again = payroll_export.export_run(db, ACTOR, "PAY-1", "csv")
    assert again["export_body"] == expected and again["export_hash"] == exported["export_hash"]
    assert payroll_export.verify_export(db, "PAY-1")["matches"] == 1


def test_text_export_and_format_switch(db: Database, seeded: None) -> None:
    _prepare(db)
    payroll.set_run_status(db, ACTOR, "PAY-1", "finalised")
    csv_hash = payroll_export.export_run(db, ACTOR, "PAY-1", "csv")["export_hash"]
    text = payroll_export.export_run(db, ACTOR, "PAY-1", "text")
    assert text["export_body"].splitlines()[0] == "linenloop payroll PAY-1 2027-03-01 to 2027-03-07"
    assert (
        text["export_body"].splitlines()[-1]
        == "TOTAL staff=2 paid_minutes=3150 overtime_minutes=300 gross_cents=105500"
    )
    assert text["export_hash"] != csv_hash
    assert payroll_export.verify_export(db, "PAY-1")["format"] == "text"


def test_run_lifecycle_guards(db: Database, seeded: None) -> None:
    _prepare(db)
    with pytest.raises(ValidationError, match="export command"):
        payroll.set_run_status(db, ACTOR, "PAY-1", "exported")
    with pytest.raises(ValidationError, match="back to draft"):
        payroll.set_run_status(db, ACTOR, "PAY-1", "draft")
    payroll.set_run_status(db, ACTOR, "PAY-1", "finalised")
    payroll_export.export_run(db, ACTOR, "PAY-1")
    with pytest.raises(StateError, match="cannot move"):
        payroll.set_run_status(db, ACTOR, "PAY-1", "cancelled")


def test_verify_unexported_run(db: Database, seeded: None) -> None:
    _prepare(db)
    with pytest.raises(StateError, match="has not been exported"):
        payroll_export.verify_export(db, "PAY-1")


def test_premium_bps_applies_to_overtime_only(db: Database, seeded: None) -> None:
    preview = payroll.preview_payroll(db, START, END, premium_bps=10000)
    line = preview["lines"][0]
    assert line["premium_cents"] == 10000 and line["base_cents"] == 90000


def test_payroll_summary(db: Database, seeded: None) -> None:
    _prepare(db)
    summary = payroll.payroll_summary(db, START, END)
    assert summary["runs"] == 1 and summary["gross_cents"] == 105500
    assert summary["premium_cents"] == 5000 and summary["allowance_cents"] == 1500
    assert payroll.payroll_summary(db, "2027-06-01", "2027-06-30")["runs"] == 0


@pytest.mark.parametrize("kwargs", [{"premium_bps": -1}, {"night_allowance_cents": -5}])
def test_preview_validation(db: Database, seeded: None, kwargs: dict) -> None:
    with pytest.raises(ValidationError):
        payroll.preview_payroll(db, START, END, **kwargs)


def test_compare_runs(db: Database, seeded: None) -> None:
    _prepare(db)
    roster_shift(db, "R3", "WSH-2", "2027-03-08T06:00", "2027-03-08T14:00")
    payroll.prepare_run(db, ACTOR, "PAY-2", "2027-03-08", "2027-03-14")
    rows = {row["staff_code"]: row for row in payroll.compare_runs(db, "PAY-1", "PAY-2")}
    assert rows["WSH-1"]["presence"] == "only_a"
    assert rows["WSH-1"]["gross_delta_cents"] == -96000
    assert rows["WSH-2"]["presence"] == "both"
    # WSH-2 week 2: 450 min at 1200/h, no allowances on PAY-2.
    assert rows["WSH-2"]["gross_cents_b"] == 9000
    assert rows["WSH-2"]["gross_delta_cents"] == 9000 - 9500
