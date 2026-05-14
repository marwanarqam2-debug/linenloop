"""Stay bookings, changeovers and term contracts: conflicts and moves."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import stay_bookings, stay_changeovers, stay_packs, stay_terms
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from stay_seed import SECOND, stay_world


def test_booking_nights_and_guest_nights(db: Database) -> None:
    stay_world(db)
    detail = stay_bookings.booking_detail(db, "BK-1")
    assert detail["nights"] == 4
    assert detail["guest_nights"] == 12
    assert detail["unit_code"] == "APT-1A"
    # The departure day is free for the next guest.
    nxt = stay_bookings.add_booking(
        db, ACTOR, "BK-3", "APT-1A", "GUEST-3", 2, "2027-07-05", "2027-07-07"
    )
    assert nxt["nights"] == 2
    listed = stay_bookings.list_bookings(db, unit_code="APT-1A", status="reserved")
    assert [row["code"] for row in listed] == ["BK-1", "BK-3"]


def test_booking_overlap_party_and_span_refused(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ConflictError, match="BK-1"):
        stay_bookings.add_booking(
            db, ACTOR, "BK-X", "APT-1A", "GUEST-X", 2, "2027-07-04", "2027-07-06"
        )
    with pytest.raises(ValidationError, match="does not fit"):
        stay_bookings.add_booking(
            db, ACTOR, "BK-X", "APT-1B", "GUEST-X", 3, "2027-07-01", "2027-07-03"
        )
    with pytest.raises(ValidationError, match="at least one night"):
        stay_bookings.add_booking(
            db, ACTOR, "BK-X", "APT-1B", "GUEST-X", 2, "2027-07-03", "2027-07-03"
        )
    with pytest.raises(ValidationError, match="channel"):
        stay_bookings.add_booking(
            db,
            ACTOR,
            "BK-X",
            "APT-1B",
            "GUEST-X",
            2,
            "2027-07-01",
            "2027-07-03",
            channel="walk_in",
        )


def test_park_booking_needs_open_season_and_hall_refuses(db: Database) -> None:
    stay_world(db)
    with pytest.raises(StateError, match="no open season"):
        stay_bookings.add_booking(
            db, ACTOR, "BK-W", "LDG-1", "GUEST-W", 4, "2027-12-01", "2027-12-05"
        )
    with pytest.raises(StateError, match="no open season"):
        # Straddling the season close is still partly shut.
        stay_bookings.add_booking(
            db, ACTOR, "BK-W", "PCH-1", "GUEST-W", 2, "2027-08-30", "2027-09-02"
        )
    pitch = stay_bookings.add_booking(
        db, ACTOR, "BK-P", "PCH-1", "GUEST-P", 2, "2027-08-30", "2027-09-01"
    )
    assert pitch["nights"] == 2
    with pytest.raises(StateError, match="term contracts"):
        stay_bookings.add_booking(
            db, ACTOR, "BK-H", "ENS-1", "GUEST-H", 1, "2027-07-01", "2027-07-03"
        )


def test_booking_checkin_checkout_dates(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ValidationError, match="--on"):
        stay_bookings.set_booking_status(db, ACTOR, "BK-1", "checked_in")
    with pytest.raises(ValidationError, match="outside the booked span"):
        stay_bookings.set_booking_status(db, ACTOR, "BK-1", "checked_in", on="2027-06-30")
    checked = stay_bookings.set_booking_status(db, ACTOR, "BK-1", "checked_in", on="2027-07-01")
    assert checked["checked_in_on"] == "2027-07-01"
    with pytest.raises(StateError, match="cannot move"):
        stay_bookings.set_booking_status(db, ACTOR, "BK-1", "cancelled")
    out = stay_bookings.set_booking_status(db, ACTOR, "BK-1", "checked_out", on="2027-07-05")
    assert out["status"] == "checked_out"
    cancelled = stay_bookings.add_booking(
        db, ACTOR, "BK-C", "APT-1B", "GUEST-C", 1, "2027-07-01", "2027-07-02"
    )
    assert cancelled["status"] == "reserved"
    stay_bookings.set_booking_status(db, ACTOR, "BK-C", "cancelled")
    # A cancelled booking frees the unit for the same nights.
    stay_bookings.add_booking(db, ACTOR, "BK-D", "APT-1B", "GUEST-D", 1, "2027-07-01", "2027-07-02")


def test_changeover_par_and_peak_quote(db: Database) -> None:
    stay_world(db)
    apartment = stay_changeovers.get_changeover(db, "CO-1")
    assert apartment["sets_required"] == 2
    assert apartment["quoted_charge_cents"] == 3600
    assert apartment["peak_bps"] == 0
    lodge = stay_changeovers.get_changeover(db, "CO-2")
    assert lodge["peak_bps"] == 2500
    assert lodge["quoted_charge_cents"] == 4500
    listed = stay_changeovers.list_changeovers(db, crew_code="CREW-A")
    assert [row["code"] for row in listed] == ["CO-1", "CO-2"]


def test_changeover_unit_and_crew_conflicts(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ConflictError, match="unit APT-1A"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1A",
            "PACK-1",
            "2027-07-05",
            "11:00",
            "13:00",
            "CREW-B",
        )
    with pytest.raises(ConflictError, match="crew CREW-A"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1B",
            "PACK-1",
            "2027-07-05",
            "11:30",
            "12:30",
            "CREW-A",
        )
    # Back-to-back windows for one crew are fine.
    ok = stay_changeovers.add_changeover(
        db,
        ACTOR,
        "CO-3",
        "APT-1B",
        "PACK-1",
        "2027-07-05",
        "12:00",
        "13:00",
        "CREW-A",
    )
    assert ok["status"] == "scheduled"
    with pytest.raises(ValidationError, match="ends after it starts"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-Y",
            "APT-1B",
            "PACK-1",
            "2027-07-06",
            "12:00",
            "12:00",
            "CREW-A",
        )


def test_changeover_booking_and_pack_rules(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ValidationError, match="departure 2027-07-05"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1A",
            "PACK-1",
            "2027-07-06",
            "10:00",
            "12:00",
            "CREW-B",
            booking_code="BK-1",
        )
    with pytest.raises(ValidationError, match="mid-stay"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1A",
            "PACK-1",
            "2027-07-05",
            "13:00",
            "14:00",
            "CREW-B",
            kind="mid_stay",
            booking_code="BK-1",
        )
    mid = stay_changeovers.add_changeover(
        db,
        ACTOR,
        "CO-M",
        "APT-1A",
        "PACK-1",
        "2027-07-03",
        "10:00",
        "11:00",
        "CREW-B",
        kind="mid_stay",
        booking_code="BK-1",
    )
    assert mid["kind"] == "mid_stay"
    with pytest.raises(ValidationError, match="student hall"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1B",
            "PACK-1",
            "2027-07-06",
            "10:00",
            "11:00",
            "CREW-B",
            kind="move_in",
        )
    stay_packs.add_pack(db, ACTOR, "PACK-D", "Draft pack", 1000)
    with pytest.raises(StateError, match="only an active pack"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1B",
            "PACK-D",
            "2027-07-06",
            "10:00",
            "11:00",
            "CREW-B",
        )
    stay_packs.add_pack(db, ACTOR, "PACK-L", "Lodge pack", 1000, unit_kind="lodge")
    stay_packs.add_pack_line(db, ACTOR, "PACK-L", "SHT-Q", 1)
    stay_packs.set_pack_status(db, SECOND, "PACK-L", "active", on="2027-01-20")
    with pytest.raises(ValidationError, match="fits lodge"):
        stay_changeovers.add_changeover(
            db,
            ACTOR,
            "CO-X",
            "APT-1B",
            "PACK-L",
            "2027-07-06",
            "10:00",
            "11:00",
            "CREW-B",
        )


def test_changeover_completion_shortfall_and_lateness(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ValidationError, match="before its"):
        stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 2, "2027-07-04")
    done = stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 1, "2027-07-06")
    assert done["status"] == "completed"
    assert done["shortfall_sets"] == 1
    assert done["late_days"] == 1
    with pytest.raises(StateError, match="only a scheduled"):
        stay_changeovers.complete_changeover(db, ACTOR, "CO-1", 2, "2027-07-06")
    with pytest.raises(ValidationError, match="changeover-complete"):
        stay_changeovers.set_changeover_status(db, ACTOR, "CO-2", "completed")
    stay_changeovers.set_changeover_status(db, ACTOR, "CO-2", "in_progress")
    full = stay_changeovers.complete_changeover(db, ACTOR, "CO-2", 2, "2027-07-10")
    assert full["shortfall_sets"] == 0


def test_term_contract_whole_weeks_and_totals(db: Database) -> None:
    stay_world(db)
    detail = stay_terms.term_detail(db, "TERM-1")
    assert detail["weeks"] == 14
    assert detail["days"] == 98
    assert detail["total_charge_cents"] == 16800
    assert detail["move_in_on"] == "2027-09-06"
    with pytest.raises(ValidationError, match="whole weeks"):
        stay_terms.add_term_contract(
            db, ACTOR, "TERM-X", "SHR-1", "RES-X", "2027-09-06", "2027-12-13", 1000
        )
    with pytest.raises(ValidationError, match="exceeds the whole term"):
        stay_terms.add_term_contract(
            db,
            ACTOR,
            "TERM-X",
            "SHR-1",
            "RES-X",
            "2027-09-06",
            "2027-09-19",
            1000,
            deposit_cents=2001,
        )
    with pytest.raises(StateError, match="student halls"):
        stay_terms.add_term_contract(
            db, ACTOR, "TERM-X", "APT-1B", "RES-X", "2027-09-06", "2027-09-19", 1000
        )


def test_term_overlap_and_move_dates(db: Database) -> None:
    stay_world(db)
    with pytest.raises(ConflictError, match="TERM-1"):
        stay_terms.add_term_contract(
            db, ACTOR, "TERM-2", "ENS-1", "RES-2", "2027-12-06", "2028-03-12", 1200
        )
    nxt = stay_terms.add_term_contract(
        db, ACTOR, "TERM-2", "ENS-1", "RES-2", "2027-12-13", "2028-03-19", 1200
    )
    assert nxt["weeks"] == 14
    with pytest.raises(ValidationError, match="outside the term"):
        stay_terms.set_term_status(db, ACTOR, "TERM-1", "completed", on="2027-12-20")
    done = stay_terms.set_term_status(db, ACTOR, "TERM-1", "completed", on="2027-12-12")
    assert done["move_out_on"] == "2027-12-12"
    listed = stay_terms.list_term_contracts(db, unit_code="ENS-1")
    assert [row["code"] for row in listed] == ["TERM-1", "TERM-2"]
