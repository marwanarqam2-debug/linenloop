"""Windows vs the event schedule; counts and grading in exact cents."""

from __future__ import annotations

import pytest

from events_seed import (
    ACTOR,
    DAMAGE_CENTS,
    LATE_FEE_CENTS,
    LOSS_CENTS,
    collected_booking,
    confirmed_booking,
    delivered_booking,
)
from linenloop import events_bookings, events_counts, events_windows
from linenloop.db import Database
from linenloop.errors import LinenloopError


def code_of(exc: pytest.ExceptionInfo[LinenloopError]) -> str:
    return exc.value.code


def test_delivery_window_must_end_before_event(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W1",
            "EV-1",
            "delivery",
            "2027-07-10T11:00",
            "2027-07-10T12:30",
        )
    assert code_of(exc) == "validation"
    assert "must end by the event start" in str(exc.value)
    # Ending exactly at the start is legal (half-open).
    window = events_windows.plan_window(
        db,
        ACTOR,
        "W2",
        "EV-1",
        "delivery",
        "2027-07-10T10:00",
        "2027-07-10T12:00",
    )
    assert window["status"] == "planned"
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W3",
            "EV-1",
            "delivery",
            "2027-07-06T08:00",
            "2027-07-06T10:00",
        )
    assert code_of(exc) == "validation"
    assert "72 hours" in str(exc.value)


def test_collection_window_must_start_after_event(db: Database) -> None:
    confirmed_booking(db)
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W1",
            "EV-1",
            "collection",
            "2027-07-10T22:00",
            "2027-07-11T01:00",
        )
    assert code_of(exc) == "validation"
    window = events_windows.plan_window(
        db,
        ACTOR,
        "W2",
        "EV-1",
        "collection",
        "2027-07-10T23:00",
        "2027-07-11T02:00",
    )
    assert window["kind"] == "collection"
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db,
            ACTOR,
            "W3",
            "EV-1",
            "collection",
            "2027-07-10T23:00",
            "2027-07-11T12:00",
        )
    assert code_of(exc) == "validation"
    assert "at most 12 hours" in str(exc.value)


def test_loading_bay_capacity(db: Database) -> None:
    confirmed_booking(db)  # FEST has 2 bays
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    events_windows.plan_window(
        db, ACTOR, "W2", "EV-1", "delivery", "2027-07-10T08:30", "2027-07-10T10:30"
    )
    with pytest.raises(LinenloopError) as exc:
        events_windows.plan_window(
            db, ACTOR, "W3", "EV-1", "delivery", "2027-07-10T09:00", "2027-07-10T11:00"
        )
    assert code_of(exc) == "conflict"
    assert "loading bay" in str(exc.value)
    # Cancelling one frees the bay.
    events_windows.set_window_status(db, ACTOR, "W2", "cancelled")
    window = events_windows.plan_window(
        db, ACTOR, "W3", "EV-1", "delivery", "2027-07-10T09:00", "2027-07-10T11:00"
    )
    assert window["code"] == "W3"


def test_window_completion_late_fee_exact(db: Database) -> None:
    collected_booking(db)
    window = events_windows.get_window(db, "WIN-C1")
    assert window["status"] == "completed"
    assert window["late_minutes"] == 40
    assert window["late_fee_cents"] == LATE_FEE_CENTS
    booking = events_bookings.get_booking(db, "EV-1")
    assert booking["late_fees_cents"] == LATE_FEE_CENTS
    board = events_windows.window_board(db, "FEST", "2027-07-11")
    assert board["has_problems"] is True
    assert board["problem_windows"] == 1
    assert board["late_fees_cents"] == LATE_FEE_CENTS
    clean = events_windows.window_board(db, "FEST", "2027-07-10")
    assert clean["has_problems"] is False


def test_window_completion_refusals(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    with pytest.raises(LinenloopError) as exc:
        events_windows.set_window_status(db, ACTOR, "W1", "completed")
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_windows.set_window_status(db, ACTOR, "W1", "completed", actual_at="2027-07-10T12:30")
    assert code_of(exc) == "state"
    assert "after the event started" in str(exc.value)
    done = events_windows.set_window_status(
        db, ACTOR, "W1", "completed", actual_at="2027-07-10T10:00"
    )
    assert done["late_minutes"] == 0
    assert done["late_fee_cents"] == 0
    with pytest.raises(LinenloopError) as exc:
        events_windows.set_window_status(db, ACTOR, "W1", "missed")
    assert code_of(exc) == "state"


def test_missed_window_board(db: Database) -> None:
    confirmed_booking(db)
    events_windows.plan_window(
        db, ACTOR, "W1", "EV-1", "delivery", "2027-07-10T08:00", "2027-07-10T10:00"
    )
    events_windows.set_window_status(db, ACTOR, "W1", "confirmed")
    missed = events_windows.set_window_status(db, ACTOR, "W1", "missed")
    assert missed["status"] == "missed"
    board = events_windows.window_board(db, "FEST", "2027-07-10")
    assert board["has_problems"] is True
    assert board["problem_windows"] == 1
    # No completed delivery window: the booking cannot be delivered.
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "delivered")
    assert code_of(exc) == "state"


def test_delivery_count_sets_delivered_quantities(db: Database) -> None:
    delivered_booking(db)
    booking = events_bookings.get_booking(db, "EV-1")
    lines = {line["item_code"]: line for line in booking["lines"]}
    assert lines["NAPKIN-E"]["delivered_qty"] == 240
    assert lines["TOWEL-E"]["delivered_qty"] == 100
    counts = events_counts.list_counts(db, "EV-1")
    assert [row["phase"] for row in counts] == ["delivery"]
    assert counts[0]["counted_by"] == ACTOR


def test_collection_grading_exact_cents(db: Database) -> None:
    collected_booking(db)
    booking = events_bookings.get_booking(db, "EV-1")
    assert booking["damage_charges_cents"] == DAMAGE_CENTS
    assert booking["loss_charges_cents"] == LOSS_CENTS
    lines = {line["item_code"]: line for line in booking["lines"]}
    towel = lines["TOWEL-E"]
    assert (towel["returned_good_qty"], towel["damaged_minor_qty"]) == (86, 4)
    assert (towel["damaged_major_qty"], towel["lost_qty"]) == (2, 8)
    # Towel harm: minor 4*800/4=800, major 2*800*3/4=1200, lost 8*800=6400.
    assert towel["charges_cents"] == 8_400
    assert lines["SHEET-E"]["charges_cents"] == 2_500
    assert lines["NAPKIN-E"]["charges_cents"] == 3_750
    variance = events_counts.count_variance(db, "EV-1")
    assert variance["has_harm"] is True
    assert variance["collection_counted"] is True
    napkin = next(
        line
        for line in variance["lines"]
        if line["item_code"] == "NAPKIN-E"  # type: ignore[union-attr]
    )
    assert napkin["short_delivered_qty"] == 10
    assert napkin["lost_qty"] == 10


def test_count_validation(db: Database) -> None:
    delivered_booking(db)
    good = {"TOWEL-E": (92, 4, 2), "SHEET-E": (24, 1, 0), "NAPKIN-E": (230, 10, 0)}
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(
            db,
            ACTOR,
            "C1",
            "EV-1",
            "collection",
            "2027-07-11T09:00",
            {"TOWEL-E": (92, 4, 2)},
        )
    assert code_of(exc) == "validation"
    assert "every booking line" in str(exc.value)
    bad = dict(good)
    bad["TOWEL-E"] = (10, 8, 5)  # damaged exceeds counted
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C2", "EV-1", "collection", "2027-07-11T09:00", bad)
    assert code_of(exc) == "validation"
    bad = dict(good)
    bad["NAPKIN-E"] = (241, 0, 0)  # more than delivered
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C3", "EV-1", "collection", "2027-07-11T09:00", bad)
    assert code_of(exc) == "validation"
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C4", "EV-1", "delivery", "2027-07-11T09:00", good)
    assert code_of(exc) == "state"  # booking already in progress


def test_count_phase_state_gates(db: Database) -> None:
    confirmed_booking(db)
    spec = {"TOWEL-E": (100, 0, 0), "SHEET-E": (25, 0, 0), "NAPKIN-E": (250, 0, 0)}
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C1", "EV-1", "collection", "2027-07-10T09:00", spec)
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C2", "EV-1", "mid_event", "2027-07-10T09:00", spec)
    assert code_of(exc) == "state"
    with pytest.raises(LinenloopError) as exc:
        events_counts.record_count(db, ACTOR, "C3", "EV-1", "weekly", "2027-07-10T09:00", spec)
    assert code_of(exc) == "validation"


def test_mid_event_count_and_collected_gate(db: Database) -> None:
    delivered_booking(db)
    count = events_counts.record_count(
        db,
        ACTOR,
        "CNT-M1",
        "EV-1",
        "mid_event",
        "2027-07-10T18:00",
        {"TOWEL-E": (95, 1, 0), "SHEET-E": (25, 0, 0), "NAPKIN-E": (235, 2, 0)},
    )
    assert count["phase"] == "mid_event"
    assert count["damage_charges_cents"] == 0  # mid-event grades nothing yet
    # Collected needs the collection window and count first.
    with pytest.raises(LinenloopError) as exc:
        events_bookings.set_booking_status(db, ACTOR, "EV-1", "collected")
    assert code_of(exc) == "state"
