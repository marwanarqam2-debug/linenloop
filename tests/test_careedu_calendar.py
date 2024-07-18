"""Term calendar, par levels, demand forecast, reports."""

from __future__ import annotations

import pytest

from careedu_seed import ACTOR, school, sheet_item, student, term_calendar
from linenloop import careedu_calendar, careedu_reports
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError


def test_term_overlap_refused(db: Database) -> None:
    school(db)
    term_calendar(db)
    with pytest.raises(ConflictError, match="overlaps"):
        careedu_calendar.add_term(
            db,
            ACTOR,
            "TERM-X",
            "SCH-1",
            "exam",
            "Exams",
            "2027-03-15",
            "2027-04-15",
            5000,
            5000,
        )
    terms = careedu_calendar.list_terms(db, "SCH-1")
    assert [t["code"] for t in terms] == ["TERM-1", "HOL-1"]


def test_par_report_term_and_holiday_scaling(db: Database) -> None:
    school(db)
    term_calendar(db)
    sheet_item(db)
    careedu_calendar.set_par_level(db, ACTOR, "SCH-1", "SHT-Q", 100, 20)
    term = careedu_calendar.par_report(db, "SCH-1", "2027-02-01", {"SHT-Q": 80})
    assert term["term_kind"] == "term"
    assert term["shortage_items"] == 1
    line = term["lines"][0]  # type: ignore[index]
    assert line["effective_par"] == 100
    assert line["shortage"] == 20
    assert line["cover_bps"] == 8000
    # Holiday par_bps 3000: ceil(100*0.3)=30, above the 20 floor.
    holiday = careedu_calendar.par_report(db, "SCH-1", "2027-04-05", {"SHT-Q": 30})
    assert holiday["lines"][0]["effective_par"] == 30  # type: ignore[index]
    assert holiday["shortage_items"] == 0


def test_par_floor_and_count_discipline(db: Database) -> None:
    school(db)
    term_calendar(db)
    sheet_item(db)
    # Holiday scaling gives ceil(50*0.3)=15, floored at stated min 20.
    careedu_calendar.set_par_level(db, ACTOR, "SCH-1", "SHT-Q", 50, 20)
    report = careedu_calendar.par_report(db, "SCH-1", "2027-04-05", {"SHT-Q": 20})
    assert report["lines"][0]["effective_par"] == 20  # type: ignore[index]
    with pytest.raises(ConflictError, match="missing"):
        careedu_calendar.par_report(db, "SCH-1", "2027-04-05", {})
    with pytest.raises(ConflictError, match="no par level"):
        careedu_calendar.par_report(db, "SCH-1", "2027-04-05", {"SHT-Q": 1, "XXX": 1})
    with pytest.raises(NotFoundError) as exc:
        careedu_calendar.par_report(db, "SCH-1", "2027-05-01", {"SHT-Q": 1})
    assert exc.value.code == "not_found"
    with pytest.raises(ConflictError, match="minimum par"):
        careedu_calendar.set_par_level(db, ACTOR, "SCH-1", "SHT-Q", 10, 20)


def test_demand_forecast_exact_arithmetic(db: Database) -> None:
    school(db)
    term_calendar(db)
    for index in range(1, 11):
        student(db, code=f"STU-{index}")
    careedu_calendar.add_demand_profile(db, ACTOR, "PROF-1", "SCH-1", "boarding", 14, 20)
    forecast = careedu_calendar.demand_forecast(db, "SCH-1", "PROF-1", "2027-02-01", 14)
    assert forecast["active_people"] == 10
    assert forecast["weekly_pieces"] == 140
    assert forecast["expected_pieces"] == 280
    assert forecast["expected_sports_kits"] == 40
    # Holiday demand_bps 2000: weekly 28 pieces, 7 days -> 28.
    holiday = careedu_calendar.demand_forecast(db, "SCH-1", "PROF-1", "2027-04-05", 7)
    assert holiday["weekly_pieces"] == 28
    assert holiday["expected_pieces"] == 28
    assert holiday["weekly_sports_kits"] == 4
    # Part-week rounds up: ceil(140*3/7) = 60 exactly; 1 day -> 20.
    assert (
        careedu_calendar.demand_forecast(db, "SCH-1", "PROF-1", "2027-02-01", 1)["expected_pieces"]
        == 20
    )


def test_institution_summary_and_segregation_report(db: Database) -> None:
    from careedu_seed import (
        bag_and_garment,
        care_home,
        ready_collection,
        resident,
        segregation_rules,
    )
    from linenloop import careedu_institutions

    care_home(db)
    segregation_rules(db)
    careedu_institutions.add_house(db, ACTOR, "WARD-A", "CARE-1", "ward", "Ward A", 4)
    resident(db, house="WARD-A")
    bag_and_garment(db)
    ready_collection(db)
    summary = careedu_reports.institution_summary(db, "CARE-1", "2027-01-13")
    assert summary["active_people"] == 1
    assert summary["house_capacity"] == 4
    assert summary["occupancy_bps"] == 2500
    assert summary["overdue_collections"] == 1
    assert summary["needs_attention"] is True
    rows = careedu_reports.segregation_summary(db, "CARE-1", "2027-01-01", "2027-01-31")
    assert len(rows) == 1
    assert rows[0]["segregation"] == "standard"
    assert rows[0]["pieces"] == 4
    assert rows[0]["piece_share_bps"] == 10000
    census = careedu_reports.garment_census(db, "CARE-1")
    assert census["total_garments"] == 1
