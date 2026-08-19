"""Campus estate: institutions, terms, halls and changeover waves."""

from __future__ import annotations

import pytest

from campus_seed import SECOND, arrival_wave, estate, institution, term
from conftest import ACTOR
from linenloop import campus_halls, campus_institutions, campus_waves
from linenloop.campus_common import apportion, daily_load, par_sets
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def test_institution_and_term_calendar(db: Database) -> None:
    estate(db)
    detail = campus_institutions.institution_detail(db, "UNI-1")
    assert detail["kind"] == "university"
    assert detail["crew_beds_per_day"] == 300
    assert detail["halls"] == 2
    assert detail["open_bed_capacity"] == 300
    assert detail["occupied_beds"] == 230
    assert [row["code"] for row in detail["terms"]] == ["TERM-AUT"]
    with pytest.raises(ValidationError):
        campus_institutions.add_institution(db, ACTOR, "UNI-2", "X", "college", 10)
    with pytest.raises(NotFoundError):
        campus_institutions.get_institution(db, "NOPE")


def test_term_date_ordering_and_overlap(db: Database) -> None:
    institution(db)
    term(db)
    # Arrival after teaching starts strands the arrival wave.
    with pytest.raises(ValidationError):
        campus_institutions.add_term(
            db,
            ACTOR,
            "T-2",
            "UNI-1",
            "Spring",
            "2028-01-17",
            "2028-03-24",
            "2028-01-18",
            "2028-03-31",
        )
    # Departure before teaching ends strands the departure wave.
    with pytest.raises(ValidationError):
        campus_institutions.add_term(
            db,
            ACTOR,
            "T-2",
            "UNI-1",
            "Spring",
            "2028-01-17",
            "2028-03-24",
            "2028-01-10",
            "2028-03-20",
        )
    # Overlapping the autumn window is refused even if ordered.
    with pytest.raises(ConflictError):
        campus_institutions.add_term(
            db,
            ACTOR,
            "T-2",
            "UNI-1",
            "Overlap",
            "2027-11-01",
            "2028-02-01",
            "2027-10-25",
            "2028-02-08",
        )
    spring = campus_institutions.add_term(
        db,
        ACTOR,
        "TERM-SPR",
        "UNI-1",
        "Spring 2028",
        "2028-01-17",
        "2028-03-24",
        "2028-01-10",
        "2028-03-31",
    )
    assert spring["status"] == "planned"
    assert spring["institution_code"] == "UNI-1"


def test_term_status_guards_open_waves(db: Database) -> None:
    estate(db)
    arrival_wave(db)
    with pytest.raises(StateError):
        campus_institutions.set_term_status(db, ACTOR, "TERM-AUT", "closed")
    campus_waves.move_wave(db, ACTOR, "WAVE-ARR", "completed", on="2027-09-16")
    opened = campus_institutions.set_term_status(db, ACTOR, "TERM-AUT", "open")
    assert opened["status"] == "open"
    closed = campus_institutions.set_term_status(db, ACTOR, "TERM-AUT", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        campus_institutions.set_term_status(db, ACTOR, "TERM-AUT", "open")


def test_hall_par_derives_from_occupancy(db: Database) -> None:
    estate(db)
    hall = campus_halls.get_hall(db, "HALL-A")
    assert hall["par_sets"] == 198  # 180 beds plus 1000 bps spare
    assert hall["occupancy_bps"] == 9000
    assert hall["weekly_washes"] == 360
    assert hall["free_beds"] == 20
    assert campus_halls.get_hall(db, "HALL-B")["par_sets"] == 60
    moved = campus_halls.set_occupancy(db, ACTOR, "HALL-A", 191)
    assert moved["par_sets"] == 211  # ceil(191 * 1.1) = ceil(210.1)
    restated = campus_halls.set_programme(db, ACTOR, "HALL-A", 0, 3)
    assert restated["par_sets"] == 191
    assert restated["weekly_washes"] == 573


def test_hall_capacity_and_closure_guards(db: Database) -> None:
    estate(db)
    with pytest.raises(ValidationError):
        campus_halls.set_occupancy(db, ACTOR, "HALL-A", 201)
    with pytest.raises(ConflictError):
        campus_halls.set_hall_status(db, ACTOR, "HALL-A", "closed")
    campus_halls.set_occupancy(db, ACTOR, "HALL-B", 0)
    closed = campus_halls.set_hall_status(db, ACTOR, "HALL-B", "refurbishing")
    assert closed["par_sets"] == 0
    with pytest.raises(StateError):
        campus_halls.set_occupancy(db, ACTOR, "HALL-B", 10)
    reopened = campus_halls.set_hall_status(db, ACTOR, "HALL-B", "open")
    assert reopened["occupied_beds"] == 0


def test_wave_daily_load_and_confirmation(db: Database) -> None:
    estate(db)
    arrival_wave(db)
    wave = campus_waves.get_wave(db, "WAVE-ARR")
    assert wave["daily_load_beds"] == 45  # 180 beds over four days
    assert wave["status"] == "confirmed"
    assert wave["confirmed_by"] == SECOND
    done = campus_waves.move_wave(db, ACTOR, "WAVE-ARR", "completed", on="2027-09-17")
    assert done["completed_on"] == "2027-09-17"
    with pytest.raises(StateError):
        campus_waves.move_wave(db, ACTOR, "WAVE-ARR", "cancelled")


def test_wave_kind_windows(db: Database) -> None:
    estate(db)
    # An arrival wave finishing after teaching starts is refused.
    with pytest.raises(ValidationError):
        campus_waves.add_wave(
            db,
            ACTOR,
            "W-1",
            "TERM-AUT",
            "HALL-A",
            "arrival",
            "2027-09-18",
            "2027-09-21",
            100,
        )
    # A departure wave starting before teaching ends is refused.
    with pytest.raises(ValidationError):
        campus_waves.add_wave(
            db,
            ACTOR,
            "W-1",
            "TERM-AUT",
            "HALL-A",
            "departure",
            "2027-12-08",
            "2027-12-12",
            100,
        )
    # A midterm wave outside teaching is refused.
    with pytest.raises(ValidationError):
        campus_waves.add_wave(
            db,
            ACTOR,
            "W-1",
            "TERM-AUT",
            "HALL-A",
            "midterm",
            "2027-09-14",
            "2027-09-15",
            100,
        )
    departure = campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-DEP",
        "TERM-AUT",
        "HALL-A",
        "departure",
        "2027-12-11",
        "2027-12-14",
        180,
    )
    assert departure["daily_load_beds"] == 45


def test_wave_crew_capacity_conflict(db: Database) -> None:
    estate(db)
    arrival_wave(db)  # commits 45 of 300 crew beds/day, 09-13..09-16
    # HALL-B turning 100 beds in one overlapping day still fits.
    campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-B",
        "TERM-AUT",
        "HALL-B",
        "arrival",
        "2027-09-14",
        "2027-09-14",
        100,
    )
    # A second institution's hall cannot join this term at all.
    campus_halls.add_hall(db, ACTOR, "HALL-S", "SCH-1", "School Hall", 80)
    with pytest.raises(ConflictError):
        campus_waves.add_wave(
            db,
            ACTOR,
            "WAVE-X",
            "TERM-AUT",
            "HALL-S",
            "arrival",
            "2027-09-15",
            "2027-09-15",
            80,
        )
    # Overbooking the shared crew: shrink the crew via a new term
    # at the school, whose crew is 100 beds/day.
    campus_institutions.add_term(
        db,
        ACTOR,
        "TERM-SCH",
        "SCH-1",
        "Autumn",
        "2027-09-11",
        "2027-12-09",
        "2027-09-09",
        "2027-12-12",
    )
    campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-S1",
        "TERM-SCH",
        "HALL-S",
        "arrival",
        "2027-09-09",
        "2027-09-09",
        80,
    )
    with pytest.raises(ConflictError):
        campus_waves.add_wave(
            db,
            ACTOR,
            "WAVE-S2",
            "TERM-SCH",
            "HALL-S",
            "arrival",
            "2027-09-09",
            "2027-09-10",
            80,  # 40/day; 80 + 40 > 100
        )


def test_wave_confirmation_is_second_person_and_dated(db: Database) -> None:
    estate(db)
    campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-1",
        "TERM-AUT",
        "HALL-A",
        "arrival",
        "2027-09-13",
        "2027-09-16",
        180,
    )
    with pytest.raises(ConflictError):
        campus_waves.move_wave(db, ACTOR, "WAVE-1", "confirmed", on="2027-09-10")
    with pytest.raises(ValidationError):
        campus_waves.move_wave(db, SECOND, "WAVE-1", "confirmed", on="2027-09-14")
    cancelled = campus_waves.move_wave(db, ACTOR, "WAVE-1", "cancelled")
    assert cancelled["status"] == "cancelled"
    # Cancellation freed the crew: the same wave plans cleanly again.
    replanned = campus_waves.add_wave(
        db,
        ACTOR,
        "WAVE-2",
        "TERM-AUT",
        "HALL-A",
        "arrival",
        "2027-09-13",
        "2027-09-16",
        180,
    )
    assert replanned["status"] == "planned"


def test_pure_helpers_exact() -> None:
    from datetime import date

    assert par_sets(0, 1000) == 0
    assert par_sets(1, 1) == 2  # any spare over one bed rounds up
    assert daily_load(181, date(2027, 9, 13), date(2027, 9, 16)) == 46
    assert apportion(100001, [("HALL-A", 180), ("HALL-B", 50)]) == [
        ("HALL-A", 78262),
        ("HALL-B", 21739),
    ]
    assert apportion(101, [("A", 1), ("B", 1), ("C", 0)]) == [
        ("A", 51),
        ("B", 50),
        ("C", 0),
    ]
    with pytest.raises(ValidationError):
        apportion(100, [("A", 0)])
