"""Venues, holds and packages: kinds, capacity, quotes in exact cents."""

from __future__ import annotations

import pytest

from events_seed import ACTOR, DEPOSIT_REQUIRED_CENTS, RENTAL_CENTS, seeded
from linenloop import events_bookings, events_packages, events_venues
from linenloop.db import Database
from linenloop.errors import LinenloopError


def code_of(exc: pytest.ExceptionInfo[LinenloopError]) -> str:
    return exc.value.code


def test_venue_round_trip_and_listing(db: Database) -> None:
    seeded(db)
    venue = events_venues.get_venue(db, "FEST")
    assert venue["kind"] == "festival_site"
    assert venue["capacity"] == 5000
    assert venue["loading_bays"] == 2
    assert venue["late_fee_cents_per_hour"] == 2500
    assert venue["status"] == "active"
    assert [row["code"] for row in events_venues.list_venues(db)] == ["FEST", "GYM1"]
    assert [row["code"] for row in events_venues.list_venues(db, kind="gym")] == ["GYM1"]
    assert events_venues.list_venues(db, status="closed") == []


def test_venue_validation_is_typed(db: Database) -> None:
    seeded(db)
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "FEST", "dup", "stadium", 100)
    assert code_of(exc) == "conflict"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "X1", "x", "castle", 100)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "X2", "x", "stadium", 0)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "X3", "x", "stadium", 100, loading_bays=0)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "X4", "x", "stadium", 100, late_fee_cents_per_hour=-1)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, ACTOR, "X5", "x", "stadium", True)  # type: ignore[arg-type]
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.get_venue(db, "NOPE")
    assert code_of(exc) == "not_found"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue(db, "", "X6", "x", "stadium", 100)
    assert code_of(exc) == "validation"
    assert "actor is required" in str(exc.value)


def test_venue_status_machine_and_close_guard(db: Database) -> None:
    seeded(db)
    suspended = events_venues.set_venue_status(db, ACTOR, "GYM1", "suspended")
    assert suspended["status"] == "suspended"
    with pytest.raises(LinenloopError) as exc:
        events_venues.set_venue_status(db, ACTOR, "GYM1", "suspended")
    assert code_of(exc) == "state"
    assert events_venues.set_venue_status(db, ACTOR, "GYM1", "active")["status"] == "active"
    assert events_venues.set_venue_status(db, ACTOR, "GYM1", "closed")["status"] == "closed"
    with pytest.raises(LinenloopError) as exc:
        events_venues.set_venue_status(db, ACTOR, "GYM1", "active")
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_venues.set_venue_status(db, ACTOR, "FEST", "demolished")
    assert code_of(exc) == "validation"


def test_package_quote_exact_cents(db: Database) -> None:
    seeded(db)
    quote = events_packages.quote_package(db, "FEST-PACK", 250, "festival_site")
    assert quote["rental_total_cents"] == RENTAL_CENTS
    assert quote["deposit_lines_cents"] == 45_000
    assert quote["deposit_required_cents"] == DEPOSIT_REQUIRED_CENTS
    assert quote["pieces"] == 375
    lines = {line["item_code"]: line for line in quote["lines"]}  # type: ignore[union-attr]
    assert lines["TOWEL-E"]["planned_qty"] == 100
    assert lines["TOWEL-E"]["rental_cents"] == 6_000
    assert lines["SHEET-E"]["planned_qty"] == 25
    assert lines["NAPKIN-E"]["deposit_cents"] == 12_500


def test_package_quote_ceils_quantities_and_buffer(db: Database) -> None:
    seeded(db)
    # 251 attendees: towels ceil(100.4)=101, sheets ceil(25.1)=26,
    # napkins 251. Rental 101*60+26*150+251*25 = 6060+3900+6275.
    quote = events_packages.quote_package(db, "FEST-PACK", 251)
    assert quote["rental_total_cents"] == 16_235
    # Deposit lines 101*200+26*500+251*50 = 20200+13000+12550=45750;
    # +10% buffer = 50325 exactly.
    assert quote["deposit_lines_cents"] == 45_750
    assert quote["deposit_required_cents"] == 50_325


def test_package_quote_refusals(db: Database) -> None:
    seeded(db)
    with pytest.raises(LinenloopError) as exc:
        events_packages.quote_package(db, "FEST-PACK", 99)
    assert code_of(exc) == "state"
    assert "below its minimum" in str(exc.value)
    with pytest.raises(LinenloopError) as exc:
        events_packages.quote_package(db, "FEST-PACK", 250, "gym")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_packages.quote_package(db, "FEST-PACK", 0)
    assert code_of(exc) == "validation"
    events_packages.add_package(db, ACTOR, "EMPTY", "empty", "gym")
    with pytest.raises(LinenloopError) as exc:
        events_packages.quote_package(db, "EMPTY", 100)
    assert code_of(exc) == "state"


def test_package_definition_validation(db: Database) -> None:
    seeded(db)
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package(db, ACTOR, "P2", "x", "festival_site,castle")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package(db, ACTOR, "P3", "x", "gym,gym")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package(db, ACTOR, "P4", "x", "gym", deposit_buffer_bps=10_001)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package_line(db, ACTOR, "FEST-PACK", "TOWEL-E", 1, 1, 1)
    assert code_of(exc) == "conflict"
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package_line(db, ACTOR, "FEST-PACK", "NOPE", 1, 1, 1)
    assert code_of(exc) == "not_found"
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package_line(db, ACTOR, "FEST-PACK", "SHEET-E", 0, 1, 1)
    assert code_of(exc) == "conflict"  # duplicate line is caught first


def test_package_retire_blocks_lines_and_bookings(db: Database) -> None:
    seeded(db)
    retired = events_packages.retire_package(db, ACTOR, "FEST-PACK")
    assert retired["status"] == "retired"
    assert len(retired["lines"]) == 3
    with pytest.raises(LinenloopError) as exc:
        events_packages.add_package_line(db, ACTOR, "FEST-PACK", "TOWEL-E", 1, 1, 1)
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_bookings.add_booking(
            db,
            ACTOR,
            "EV-X",
            "FEST",
            "FEST-01",
            "FEST-PACK",
            "x",
            "2027-07-10T12:00",
            "2027-07-10T23:00",
            250,
        )
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_packages.retire_package(db, ACTOR, "FEST-PACK")
    assert code_of(exc) == "state"


def test_venue_hold_blocks_and_calendar_flags(db: Database) -> None:
    seeded(db)
    hold = events_venues.add_venue_hold(
        db,
        ACTOR,
        "HOLD-1",
        "FEST",
        "maintenance",
        "2027-07-12T00:00",
        "2027-07-13T00:00",
        "turf repair",
    )
    assert hold["venue_code"] == "FEST"
    assert hold["kind"] == "maintenance"
    calendar = events_venues.venue_calendar(db, "FEST", "2027-07-01T00:00", "2027-08-01T00:00")
    assert calendar["has_conflicts"] is False
    assert [row["code"] for row in calendar["holds"]] == ["HOLD-1"]  # type: ignore[union-attr]
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue_hold(
            db,
            ACTOR,
            "HOLD-2",
            "FEST",
            "site_closure",
            "2027-07-13T00:00",
            "2027-07-12T00:00",
            "reversed",
        )
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_venues.add_venue_hold(
            db,
            ACTOR,
            "HOLD-3",
            "FEST",
            "party",
            "2027-07-14T00:00",
            "2027-07-15T00:00",
            "bad kind",
        )
    assert code_of(exc) == "validation"
