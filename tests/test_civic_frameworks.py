"""Frameworks, call-offs and housing: ceilings and snapshot charges."""

from __future__ import annotations

import pytest

from civic_seed import SECOND, active_calloff, civic_world
from conftest import ACTOR
from linenloop import civic_calloffs, civic_frameworks, civic_housing, civic_voids
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_calloff_activation_commits_ceiling(db: Database) -> None:
    civic_world(db)
    active_calloff(db)
    framework = civic_frameworks.get_framework(db, "FW-1")
    assert framework["committed_cents"] == 1_200_001
    assert framework["headroom_cents"] == 50_000_000 - 1_200_001
    calloff = civic_calloffs.get_calloff(db, "CO-1")
    assert calloff["status"] == "active"
    assert calloff["lines_cents"] == calloff["value_cents"]
    assert calloff["budget_code"] == "BY-2027"


def test_lines_must_price_value_exactly_before_activation(db: Database) -> None:
    civic_world(db)
    civic_calloffs.add_calloff(
        db,
        ACTOR,
        "CO-X",
        "FW-1",
        "Part priced",
        "laundry",
        "2027-04-01",
        "2027-09-30",
        100_000,
    )
    civic_calloffs.add_calloff_line(db, ACTOR, "CO-X", "SHEET", 10, 800)
    with pytest.raises(ConflictError, match="not its 100000 cent value"):
        civic_calloffs.move_calloff(db, ACTOR, "CO-X", "activate", on="2027-04-01")
    with pytest.raises(ValidationError, match="more than the 100000 cent value"):
        civic_calloffs.add_calloff_line(db, ACTOR, "CO-X", "TOWEL", 200, 800)


def test_activation_refuses_past_ceiling_and_outside_term(db: Database) -> None:
    civic_world(db)
    with pytest.raises(ValidationError, match="outside framework FW-1 term"):
        civic_calloffs.add_calloff(
            db,
            ACTOR,
            "CO-LATE",
            "FW-1",
            "Too long",
            "rental",
            "2030-04-01",
            "2032-03-31",
            100_000,
        )
    civic_calloffs.add_calloff(
        db,
        ACTOR,
        "CO-BIG",
        "FW-1",
        "Whole ceiling plus",
        "mixed",
        "2027-04-01",
        "2031-03-31",
        50_000_001,
    )
    with pytest.raises(ConflictError, match="exceeds framework FW-1 headroom"):
        civic_calloffs.move_calloff(db, ACTOR, "CO-BIG", "activate", on="2027-04-01")


def test_delivery_completes_and_cancel_rules(db: Database) -> None:
    civic_world(db)
    active_calloff(db)
    with pytest.raises(ValidationError, match="more than the 1200001 cent value"):
        civic_calloffs.move_calloff(
            db, ACTOR, "CO-1", "deliver", amount_cents=1_200_002, on="2027-05-01"
        )
    calloff = civic_calloffs.move_calloff(
        db, ACTOR, "CO-1", "deliver", amount_cents=200_001, on="2027-05-01"
    )
    assert calloff["remaining_cents"] == 1_000_000
    with pytest.raises(StateError, match="complete it instead of cancelling"):
        civic_calloffs.move_calloff(db, ACTOR, "CO-1", "cancel")
    calloff = civic_calloffs.move_calloff(
        db, ACTOR, "CO-1", "deliver", amount_cents=1_000_000, on="2027-06-01"
    )
    assert calloff["status"] == "completed"
    assert calloff["delivered_bps"] == 10000
    # Completed money stays committed against the ceiling.
    assert civic_frameworks.get_framework(db, "FW-1")["committed_cents"] == 1_200_001
    with pytest.raises(ConflictError, match="committed against it"):
        civic_frameworks.set_framework_status(db, ACTOR, "FW-1", "cancelled")


def test_cancelled_calloff_frees_ceiling(db: Database) -> None:
    civic_world(db)
    civic_calloffs.add_calloff(
        db,
        ACTOR,
        "CO-C",
        "FW-1",
        "Never delivered",
        "laundry",
        "2027-04-01",
        "2027-09-30",
        300_000,
    )
    civic_calloffs.move_calloff(db, ACTOR, "CO-C", "activate", on="2027-04-01")
    assert civic_frameworks.get_framework(db, "FW-1")["committed_cents"] == 300_000
    civic_calloffs.move_calloff(db, ACTOR, "CO-C", "cancel")
    assert civic_frameworks.get_framework(db, "FW-1")["committed_cents"] == 0


def test_void_turnaround_and_charge(db: Database) -> None:
    civic_world(db)
    civic_voids.add_void(db, ACTOR, "VOID-1", "HP-1", "PROP-1", "2027-04-03")
    with pytest.raises(ConflictError, match="already has live void VOID-1"):
        civic_voids.add_void(db, ACTOR, "VOID-2", "HP-1", "PROP-1", "2027-04-04")
    civic_voids.move_void(db, ACTOR, "VOID-1", "start", "2027-04-05")
    void = civic_voids.move_void(db, ACTOR, "VOID-1", "ready", "2027-04-13")
    assert void["turnaround_days"] == 10
    assert void["charge_cents"] == 45_000
    programme = civic_housing.get_programme(db, "HP-1")
    assert programme["voids_completed"] == 1
    assert programme["charged_cents"] == 45_000
    void = civic_voids.move_void(db, ACTOR, "VOID-1", "relet", "2027-04-20")
    assert void["status"] == "relet"
    # The property can fall void again once relet.
    civic_voids.add_void(db, ACTOR, "VOID-3", "HP-1", "PROP-1", "2027-09-01")


def test_pack_return_refund_and_write_off(db: Database) -> None:
    civic_world(db)
    civic_voids.issue_pack(db, ACTOR, "PACK-1", "HP-1", "PROP-2", "TEN-1", "2027-04-10", 24)
    with pytest.raises(ConflictError, match="already holds issued pack PACK-1"):
        civic_voids.issue_pack(db, ACTOR, "PACK-2", "HP-1", "PROP-2", "TEN-1", "2027-04-11", 24)
    pack = civic_voids.move_pack(db, ACTOR, "PACK-1", "return", "2027-10-10", refund_bps=4000)
    assert pack["refund_cents"] == 5000  # 40% of the 12500 snapshot
    programme = civic_housing.get_programme(db, "HP-1")
    assert programme["packs_issued"] == 1
    assert programme["charged_cents"] == 7500
    civic_voids.issue_pack(db, ACTOR, "PACK-3", "HP-1", "PROP-3", "TEN-2", "2027-05-01", 24)
    with pytest.raises(ConflictError, match="second person"):
        civic_voids.move_pack(db, ACTOR, "PACK-3", "write_off", "2027-11-01")
    pack = civic_voids.move_pack(db, SECOND, "PACK-3", "write_off", "2027-11-01")
    assert pack["status"] == "written_off"
    assert civic_housing.get_programme(db, "HP-1")["charged_cents"] == 20_000


def test_programme_guards(db: Database) -> None:
    civic_world(db)
    civic_housing.add_programme(
        db,
        ACTOR,
        "HP-D",
        "Draft programme",
        "HA-02",
        "2027-04-01",
        "2028-03-31",
        100,
    )
    with pytest.raises(StateError, match="need an active programme"):
        civic_voids.add_void(db, ACTOR, "VOID-D", "HP-D", "PROP-9", "2027-04-03")
    with pytest.raises(ValidationError, match="outside programme HP-1"):
        civic_voids.add_void(db, ACTOR, "VOID-E", "HP-1", "PROP-9", "2028-04-03")
