"""Absence analytics: Bradford, patterns, cost, cover success."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import absence_analytics as absence
from linenloop import absence_reports, leave
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.workforce_common import bradford_band, bradford_factor
from workforce_seed import make_staff, seed_plant_staff

START, END = "2027-03-01", "2027-03-31"


@pytest.fixture()
def seeded(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    make_staff(db, "WSH-2", hourly_rate_cents=1200)


@pytest.mark.parametrize(
    "spells,days,factor,band",
    [
        (0, 0, 0, "low"),
        (1, 10, 10, "low"),
        (2, 5, 20, "low"),
        (5, 5, 125, "high"),
        (4, 4, 64, "medium"),
        (10, 10, 1000, "very_high"),
        (7, 7, 343, "high"),
    ],
)
def test_bradford_arithmetic(spells: int, days: int, factor: int, band: str) -> None:
    assert bradford_factor(spells, days) == factor
    assert bradford_band(factor) == band


def test_report_defaults_scheduled_minutes(db: Database, seeded: None) -> None:
    # Mon-Fri at a 2400-minute contract week = 2400 scheduled minutes.
    case = absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-05")
    assert case["scheduled_minutes"] == 2400 and case["calendar_days"] == 5
    assert case["status"] == "reported"
    # Wage cost 2400 x 2000/60; no cover yet.
    assert case["wage_cost_cents"] == 80000 and case["cover_cost_cents"] == 0
    assert case["uncovered_minutes"] == 2400


def test_report_overlap_and_validation(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-02")
    with pytest.raises(ConflictError, match="already has absence case ABS-1"):
        absence.report_absence(db, ACTOR, "ABS-2", "WSH-1", "sick", "2027-03-02", "2027-03-03")
    with pytest.raises(ValidationError, match="absence kind"):
        absence.report_absence(db, ACTOR, "ABS-3", "WSH-1", "holiday", "2027-03-08", "2027-03-08")
    with pytest.raises(ValidationError, match="scheduled minutes"):
        absence.report_absence(
            db, ACTOR, "ABS-3", "WSH-1", "sick", "2027-03-08", "2027-03-08", scheduled_minutes=-1
        )


def test_assign_cover_costs(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-05")
    case = absence.assign_cover(db, ACTOR, "ABS-1", "WSH-2", cover_minutes=1200)
    assert case["status"] == "covered" and case["cover_staff_code"] == "WSH-2"
    # Cover 1200 min at 1200/h = 24000 base + 12000 premium (50%).
    assert case["cover_cost_cents"] == 36000
    assert case["total_cost_cents"] == 116000 and case["uncovered_minutes"] == 1200
    assert absence.set_absence_status(db, ACTOR, "ABS-1", "closed")["status"] == "closed"


def test_assign_cover_guards(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-02")
    with pytest.raises(ValidationError, match="own absence"):
        absence.assign_cover(db, ACTOR, "ABS-1", "WSH-1")
    with pytest.raises(ValidationError, match="cover minutes"):
        absence.assign_cover(db, ACTOR, "ABS-1", "WSH-2", cover_minutes=99999)
    record = leave.request_leave(db, ACTOR, "WSH-2", "annual", "2027-03-02", "2027-03-02")
    leave.decide_leave(db, ACTOR, int(record["id"]), "approved")
    with pytest.raises(ConflictError, match="approved annual leave"):
        absence.assign_cover(db, ACTOR, "ABS-1", "WSH-2")


def test_case_lifecycle(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "unpaid", "2027-03-01", "2027-03-01")
    with pytest.raises(ValidationError, match="assign-cover"):
        absence.set_absence_status(db, ACTOR, "ABS-1", "covered")
    assert absence.set_absence_status(db, ACTOR, "ABS-1", "uncovered")["status"] == "uncovered"
    # Cover can still be found after marking uncovered.
    assert absence.assign_cover(db, ACTOR, "ABS-1", "WSH-2")["status"] == "covered"
    absence.set_absence_status(db, ACTOR, "ABS-1", "closed")
    with pytest.raises(StateError, match="cannot move"):
        absence.set_absence_status(db, ACTOR, "ABS-1", "cancelled")


def _five_mondays(db: Database) -> None:
    for index, day in enumerate(
        ("2027-03-01", "2027-03-08", "2027-03-15", "2027-03-22", "2027-03-29")
    ):
        absence.report_absence(db, ACTOR, f"ABS-{index}", "WSH-1", "sick", day, day)


def test_bradford_report(db: Database, seeded: None) -> None:
    _five_mondays(db)
    absence.report_absence(db, ACTOR, "ABS-LONG", "WSH-2", "sick", "2027-03-01", "2027-03-10")
    rows = absence_reports.bradford_report(db, START, END)
    # Five 1-day spells: 25 x 5 = 125 (high) beats one 10-day spell: 10.
    assert [
        (r["staff_code"], r["spells"], r["days"], r["bradford_factor"], r["band"]) for r in rows
    ] == [("WSH-1", 5, 5, 125, "high"), ("WSH-2", 1, 10, 10, "low")]
    assert [r["staff_code"] for r in absence_reports.bradford_report(db, START, END, 100)] == [
        "WSH-1"
    ]


def test_bradford_clips_to_period(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-02-25", "2027-03-03")
    rows = absence_reports.bradford_report(db, START, END)
    assert rows[0]["days"] == 3 and rows[0]["bradford_factor"] == 3


def test_patterns(db: Database, seeded: None) -> None:
    _five_mondays(db)
    absence.report_absence(db, ACTOR, "ABS-FRI", "WSH-2", "unpaid", "2027-03-05", "2027-03-05")
    patterns = absence_reports.absence_patterns(db, START, END)
    assert patterns["cases"] == 6
    assert patterns["by_weekday"]["mon"] == 5 and patterns["by_weekday"]["fri"] == 1
    assert patterns["monday_friday_cases"] == 6 and patterns["monday_friday_bps"] == 10000
    assert patterns["by_kind"] == {"sick": 5, "unpaid": 1}
    assert patterns["by_month"] == {"2027-03": 6}


def test_cover_success_and_costs(db: Database, seeded: None) -> None:
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-01")
    absence.assign_cover(db, ACTOR, "ABS-1", "WSH-2")  # full 480 minutes
    absence.report_absence(db, ACTOR, "ABS-2", "WSH-1", "sick", "2027-03-08", "2027-03-08")
    absence.set_absence_status(db, ACTOR, "ABS-2", "uncovered")
    absence.report_absence(db, ACTOR, "ABS-3", "WSH-2", "sick", "2027-03-09", "2027-03-09")
    success = absence_reports.cover_success(db, START, END)
    assert success["cases"] == 3 and success["pending"] == 1 and success["resolved"] == 2
    assert success["case_success_bps"] == 5000
    assert success["scheduled_minutes"] == 960 and success["cover_minutes"] == 480
    assert success["minute_success_bps"] == 5000
    costs = absence_reports.absence_costs(db, START, END)
    washer = [row for row in costs if row["role"] == "washer_operator"]
    assert len(washer) == 1 and washer[0]["cases"] == 3
    overview = absence_reports.absence_overview(db, START, END)
    assert overview["cases"] == 3 and overview["case_success_bps"] == 5000


def test_linked_leave_must_belong_to_member(db: Database, seeded: None) -> None:
    record = leave.request_leave(db, ACTOR, "WSH-2", "sick", "2027-03-01", "2027-03-01")
    with pytest.raises(ValidationError, match="different staff member"):
        absence.report_absence(
            db,
            ACTOR,
            "ABS-1",
            "WSH-1",
            "sick",
            "2027-03-01",
            "2027-03-01",
            leave_id=int(record["id"]),
        )
    own = leave.request_leave(db, ACTOR, "WSH-1", "sick", "2027-03-01", "2027-03-01")
    case = absence.report_absence(
        db, ACTOR, "ABS-1", "WSH-1", "sick", "2027-03-01", "2027-03-01", leave_id=int(own["id"])
    )
    assert case["leave_id"] == own["id"]


def test_absence_rate_and_triggers(db: Database, seeded: None) -> None:
    _five_mondays(db)
    rate = absence_reports.absence_rate(db, START, END)
    # Lost 5 x 480; contracted 2 staff x 2400 x 31/7 floored each.
    assert rate["lost_minutes"] == 2400
    assert rate["contracted_minutes"] == 2 * (2400 * 31 // 7)
    assert rate["absence_rate_bps"] == 1129
    triggers = absence_reports.trigger_reviews(db, START, END)
    assert len(triggers) == 1 and triggers[0]["staff_code"] == "WSH-1"
    assert "bradford 125 (high)" in triggers[0]["triggers"]
    assert "5 spells" in triggers[0]["triggers"]
