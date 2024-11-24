"""Voyages, port calls and turnaround feasibility/lifecycle."""

from __future__ import annotations

import pytest

from linenloop import (
    maritime_calls,
    maritime_ports,
    maritime_turnaround_views,
    maritime_turnarounds,
    maritime_vessels,
    maritime_voyages,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from maritime_seed import (
    ACTOR,
    seed_completed_turnaround,
    seed_programme,
    seed_route_voyage_call,
    seed_turnaround,
    seed_vessel,
)


def test_voyage_and_call_detail(db: Database) -> None:
    seed_route_voyage_call(db)
    voyage = maritime_voyages.voyage_detail(db, "VOY-1")
    assert voyage["vessel_code"] == "AURORA"
    assert voyage["route_code"] == "MED"
    assert voyage["port_call_count"] == 1
    assert voyage["passengers_disembark"] == 900
    assert voyage["passengers_embark"] == 950
    call = maritime_calls.get_port_call(db, "CALL-1")
    assert call["port_code"] == "SOU"
    assert call["voyage_code"] == "VOY-1"
    assert call["purpose"] == "turnaround"
    listed = maritime_voyages.list_voyages(db, vessel="AURORA")
    assert isinstance(listed, list)
    assert [row["code"] for row in listed] == ["VOY-1"]


def test_voyage_overlap_and_span_guards(db: Database) -> None:
    seed_route_voyage_call(db)
    with pytest.raises(ConflictError, match="already holds voyage VOY-1"):
        maritime_voyages.add_voyage(db, ACTOR, "VOY-2", "AURORA", None, "2027-06-05", "2027-06-12")
    with pytest.raises(ValidationError, match="period end"):
        maritime_voyages.add_voyage(db, ACTOR, "VOY-2", "AURORA", None, "2027-07-02", "2027-07-01")
    maritime_vessels.set_vessel_status(db, ACTOR, "FERRY1", "laid_up")
    with pytest.raises(StateError, match="laid_up"):
        maritime_voyages.add_voyage(db, ACTOR, "VOY-F", "FERRY1", None, "2027-07-01", "2027-07-02")


def test_port_call_conflicts(db: Database) -> None:
    seed_route_voyage_call(db)
    # Same vessel overlapping its live call.
    with pytest.raises(ConflictError, match="already holds port call CALL-1"):
        maritime_calls.add_port_call(
            db,
            ACTOR,
            "CALL-2",
            "AURORA",
            "BCN",
            "transit",
            "2027-06-01T12:00",
            "2027-06-01T20:00",
        )
    # Passengers beyond berths.
    with pytest.raises(ValidationError, match="exceed vessel AURORA berths"):
        maritime_calls.add_port_call(
            db,
            ACTOR,
            "CALL-2",
            "AURORA",
            "BCN",
            "turnaround",
            "2027-06-03T06:00",
            "2027-06-03T18:00",
            passengers_embark=1001,
        )
    # Turnaround purpose with no passengers.
    with pytest.raises(ValidationError, match="must disembark or embark"):
        maritime_calls.add_port_call(
            db,
            ACTOR,
            "CALL-2",
            "AURORA",
            "BCN",
            "turnaround",
            "2027-06-03T06:00",
            "2027-06-03T18:00",
        )
    # Window outside the voyage span.
    with pytest.raises(ValidationError, match="outside voyage VOY-1"):
        maritime_calls.add_port_call(
            db,
            ACTOR,
            "CALL-2",
            "AURORA",
            "BCN",
            "transit",
            "2027-06-09T06:00",
            "2027-06-09T18:00",
            voyage_code="VOY-1",
        )
    # Half-open overlap: arriving exactly at departure is allowed.
    call = maritime_calls.add_port_call(
        db,
        ACTOR,
        "CALL-2",
        "AURORA",
        "BCN",
        "transit",
        "2027-06-01T18:00",
        "2027-06-02T06:00",
        voyage_code="VOY-1",
    )
    assert call["status"] == "planned"


def test_port_berth_capacity_conflict(db: Database) -> None:
    seed_vessel(db)
    maritime_calls.add_port_call(
        db,
        ACTOR,
        "CALL-T1",
        "AURORA",
        "TINY",
        "transit",
        "2027-06-01T06:00",
        "2027-06-01T18:00",
    )
    # TINY has one berth; the ferry cannot also berth then.
    with pytest.raises(ConflictError, match="1 berth"):
        maritime_calls.add_port_call(
            db,
            ACTOR,
            "CALL-T2",
            "FERRY1",
            "TINY",
            "transit",
            "2027-06-01T12:00",
            "2027-06-01T20:00",
        )
    with pytest.raises(ConflictError, match="live port call"):
        maritime_ports.set_port_status(db, ACTOR, "TINY", "closed")


def test_voyage_lifecycle_and_cascade(db: Database) -> None:
    seed_route_voyage_call(db)
    with pytest.raises(StateError, match="cannot move from planned to completed"):
        maritime_voyages.set_voyage_status(db, ACTOR, "VOY-1", "completed")
    sailing = maritime_voyages.set_voyage_status(db, ACTOR, "VOY-1", "sailing")
    assert sailing["status"] == "sailing"
    with pytest.raises(ConflictError, match="open port call"):
        maritime_voyages.set_voyage_status(db, ACTOR, "VOY-1", "completed")
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "confirmed")
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "in_port")
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "departed")
    completed = maritime_voyages.set_voyage_status(db, ACTOR, "VOY-1", "completed")
    assert completed["status"] == "completed"


def test_voyage_cancel_cancels_calls(db: Database) -> None:
    seed_route_voyage_call(db)
    cancelled = maritime_voyages.set_voyage_status(db, ACTOR, "VOY-1", "cancelled")
    assert cancelled["status"] == "cancelled"
    assert maritime_calls.get_port_call(db, "CALL-1")["status"] == "cancelled"
    rows = db.query("SELECT action FROM audit_log WHERE action = 'maritime_port_call.status'")
    assert len(rows) == 1


def test_turnaround_plan_exact_arithmetic(db: Database) -> None:
    seed_turnaround(db)
    detail = maritime_turnaround_views.turnaround_detail(db, "TA-1")
    assert detail["required_pieces"] == 5900
    assert detail["capacity_pieces"] == 16000
    assert detail["shortfall_pieces"] == 0
    assert detail["feasible"] == 1
    assert detail["negative"] is False
    assert detail["window_minutes"] == 480
    lines = {line["item_kind"]: line["required_pieces"] for line in detail["lines"]}
    assert lines == {"sheet": 1900, "duvet": 950, "pillowcase": 1900, "towel": 950}
    feasibility = maritime_turnaround_views.turnaround_feasibility(db, "TA-1")
    assert feasibility["headroom_pieces"] == 10100
    assert feasibility["feasible"] is True
    capacity = maritime_ports.port_capacity_on(db, "SOU", "2027-06-01")
    assert capacity["committed_pieces"] == 5900
    assert capacity["headroom_pieces"] == 42100


def test_turnaround_infeasible_shortfall(db: Database) -> None:
    seed_vessel(db)
    seed_programme(db)
    maritime_calls.add_port_call(
        db,
        ACTOR,
        "CALL-T",
        "AURORA",
        "TINY",
        "turnaround",
        "2027-06-02T06:00",
        "2027-06-02T12:00",
        passengers_disembark=100,
        passengers_embark=100,
    )
    plan = maritime_turnarounds.plan_turnaround(
        db,
        ACTOR,
        "TA-T",
        "CALL-T",
        "CRUISE-SET",
        "2027-06-02T07:00",
        "2027-06-02T09:00",
        100,
        100,
        0,
    )
    # Required 100x6=600; capacity 2400x120/1440=200; shortfall 400.
    assert plan["required_pieces"] == 600
    assert plan["capacity_pieces"] == 200
    assert plan["shortfall_pieces"] == 400
    assert plan["feasible"] == 0
    assert plan["negative"] is True
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-T", "confirmed")
    with pytest.raises(ConflictError, match="infeasible: shortfall 400"):
        maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-T", "ready")


def test_turnaround_capacity_shared_with_overlap(db: Database) -> None:
    seed_turnaround(db)
    # A second vessel turnaround overlapping at SOU sees TA-1's 5900
    # committed against the prorated capacity of its own window.
    from linenloop import maritime_ship

    maritime_ship.add_ship_programme(
        db, ACTOR, "FERRY-SET", "Ferry set", "ferry", 4, 1, 300, 2, 120, 1500
    )
    maritime_calls.add_port_call(
        db,
        ACTOR,
        "CALL-F",
        "FERRY1",
        "SOU",
        "turnaround",
        "2027-06-01T06:00",
        "2027-06-01T18:00",
        passengers_disembark=150,
        passengers_embark=180,
    )
    plan = maritime_turnarounds.plan_turnaround(
        db,
        ACTOR,
        "TA-F",
        "CALL-F",
        "FERRY-SET",
        "2027-06-01T07:00",
        "2027-06-01T15:00",
        150,
        180,
        10,
    )
    assert plan["required_pieces"] == 180 * 4 + 10
    assert plan["capacity_pieces"] == 16000 - 5900
    assert plan["feasible"] == 1


def test_turnaround_plan_guards(db: Database) -> None:
    seed_route_voyage_call(db)
    seed_programme(db)
    with pytest.raises(ValidationError, match="outside port call"):
        maritime_turnarounds.plan_turnaround(
            db,
            ACTOR,
            "TA-X",
            "CALL-1",
            "CRUISE-SET",
            "2027-06-01T05:00",
            "2027-06-01T15:00",
            900,
            950,
            100,
        )
    with pytest.raises(ValidationError, match="set counts exceed"):
        maritime_turnarounds.plan_turnaround(
            db,
            ACTOR,
            "TA-X",
            "CALL-1",
            "CRUISE-SET",
            "2027-06-01T07:00",
            "2027-06-01T15:00",
            900,
            1001,
            100,
        )
    with pytest.raises(ValidationError, match="crew sets exceed"):
        maritime_turnarounds.plan_turnaround(
            db,
            ACTOR,
            "TA-X",
            "CALL-1",
            "CRUISE-SET",
            "2027-06-01T07:00",
            "2027-06-01T15:00",
            900,
            950,
            401,
        )
    maritime_turnarounds.plan_turnaround(
        db,
        ACTOR,
        "TA-1",
        "CALL-1",
        "CRUISE-SET",
        "2027-06-01T07:00",
        "2027-06-01T15:00",
        900,
        950,
        100,
    )
    with pytest.raises(ConflictError, match="already holds turnaround TA-1"):
        maritime_turnarounds.plan_turnaround(
            db,
            ACTOR,
            "TA-2",
            "CALL-1",
            "CRUISE-SET",
            "2027-06-01T07:00",
            "2027-06-01T15:00",
            900,
            950,
            100,
        )
    with pytest.raises(ConflictError, match="live turnaround TA-1"):
        maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "cancelled")


def test_turnaround_lifecycle_and_charge(db: Database) -> None:
    seed_completed_turnaround(db)
    detail = maritime_turnaround_views.turnaround_detail(db, "TA-1")
    assert detail["status"] == "completed"
    assert detail["delivered_pieces"] == 5900
    assert detail["collected_pieces"] == 5400
    assert detail["charge_cents"] == 5900 * 185
    assert detail["completed_by"] == ACTOR
    assert detail["completed_on"] == "2027-06-01"
    with pytest.raises(StateError, match="cannot move from completed"):
        maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "cancelled")


def test_turnaround_completion_guards(db: Database) -> None:
    seed_turnaround(db)
    with pytest.raises(StateError, match="confirm it before"):
        maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "ready")
    maritime_calls.set_port_call_status(db, ACTOR, "CALL-1", "confirmed")
    maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "ready")
    maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "in_progress")
    with pytest.raises(ValidationError, match="needs --delivered-pieces"):
        maritime_turnarounds.advance_turnaround(db, ACTOR, "TA-1", "completed", on="2027-06-01")
    with pytest.raises(ValidationError, match="exceed required"):
        maritime_turnarounds.advance_turnaround(
            db,
            ACTOR,
            "TA-1",
            "completed",
            delivered_pieces=5901,
            collected_pieces=5400,
            on="2027-06-01",
        )
    with pytest.raises(ValidationError, match="completion note"):
        maritime_turnarounds.advance_turnaround(
            db,
            ACTOR,
            "TA-1",
            "completed",
            delivered_pieces=5800,
            collected_pieces=5400,
            on="2027-06-01",
        )
    done = maritime_turnarounds.advance_turnaround(
        db,
        ACTOR,
        "TA-1",
        "completed",
        delivered_pieces=5800,
        collected_pieces=5400,
        on="2027-06-01",
        note="100 towel pieces short; supplied from par",
    )
    assert done["charge_cents"] == 5800 * 185
    assert done["completion_note"] == "100 towel pieces short; supplied from par"
