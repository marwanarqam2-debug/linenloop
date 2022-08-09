"""Piece lifecycle: transitions, context rules, wash counting, loss."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_plant, seed_customer_item
from linenloop import laundry, pieces
from linenloop import piece_lifecycle as life
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.sites import add_site


@pytest.fixture()
def fleet(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    make_plant(db, code="SOUTH", name="South plant")
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    add_site(db, ACTOR, "HTL-01", "annex", "Annex")
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 4, plant_code="NORTH")


def test_full_cycle_counts_one_wash(db: Database, fleet: None) -> None:
    tag = "SHT-000001"
    life.move_piece(db, ACTOR, tag, "dispatch", plant_code="NORTH", scanned_at="2027-01-02T08:00")
    piece = life.move_piece(
        db,
        ACTOR,
        tag,
        "deliver",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-02T10:00",
    )
    assert piece["status"] == "at_customer"
    assert piece["site_code"] == "north"
    life.move_piece(
        db,
        ACTOR,
        tag,
        "collect",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-05T09:00",
    )
    life.move_piece(
        db, ACTOR, tag, "receive_soiled", plant_code="NORTH", scanned_at="2027-01-05T15:00"
    )
    laundry.create_batch(db, ACTOR, "WB-1", "standard", capacity_grams=100000, plant_code="NORTH")
    life.move_piece(db, ACTOR, tag, "wash_start", batch_code="WB-1", scanned_at="2027-01-06T07:00")
    piece = life.move_piece(
        db, ACTOR, tag, "wash_finish", batch_code="WB-1", scanned_at="2027-01-06T09:00"
    )
    assert piece["status"] == "plant_clean"
    assert piece["wash_count"] == 1
    history = life.piece_history(db, tag)
    assert [row["event_kind"] for row in history] == [
        "commission",
        "dispatch",
        "deliver",
        "collect",
        "receive_soiled",
        "wash_start",
        "wash_finish",
    ]


def test_illegal_transition_refused(db: Database, fleet: None) -> None:
    with pytest.raises(StateError, match="plant_clean"):
        life.move_piece(db, ACTOR, "SHT-000001", "collect", customer_code="HTL-01")
    assert pieces.get_piece(db, "SHT-000001")["status"] == "plant_clean"


def test_collect_at_wrong_site_refused(db: Database, fleet: None) -> None:
    tag = "SHT-000002"
    life.move_piece(db, ACTOR, tag, "deliver", customer_code="HTL-01", site_code="north")
    with pytest.raises(StateError, match="site north"):
        life.move_piece(db, ACTOR, tag, "collect", customer_code="HTL-01", site_code="annex")


def test_wash_at_wrong_plant_refused(db: Database, fleet: None) -> None:
    tag = "SHT-000003"
    life.move_piece(db, ACTOR, tag, "deliver", customer_code="HTL-01", site_code="north")
    life.move_piece(db, ACTOR, tag, "collect", customer_code="HTL-01", site_code="north")
    life.move_piece(db, ACTOR, tag, "receive_soiled", plant_code="NORTH")
    laundry.create_batch(db, ACTOR, "WB-S", "standard", capacity_grams=100000, plant_code="SOUTH")
    with pytest.raises(StateError, match=r"another plant|elsewhere"):
        life.move_piece(db, ACTOR, tag, "wash_start", batch_code="WB-S")


def test_wrong_programme_batch_refused(db: Database, fleet: None) -> None:
    laundry.create_batch(db, ACTOR, "WB-D", "delicate", capacity_grams=100000, plant_code="NORTH")
    with pytest.raises(StateError, match="delicate"):
        life.move_piece(db, ACTOR, "SHT-000001", "wash_start", batch_code="WB-D")


def test_backwards_scan_clock_refused(db: Database, fleet: None) -> None:
    life.move_piece(db, ACTOR, "SHT-000001", "dispatch", scanned_at="2027-01-02T08:00")
    with pytest.raises(ConflictError, match="before"):
        life.move_piece(
            db,
            ACTOR,
            "SHT-000001",
            "deliver",
            customer_code="HTL-01",
            scanned_at="2027-01-02T07:00",
        )


def test_quarantine_repair_and_retire(db: Database, fleet: None) -> None:
    tag = "SHT-000004"
    life.move_piece(db, ACTOR, tag, "quarantine", note="suspect contamination")
    piece = life.move_piece(db, ACTOR, tag, "quarantine_release")
    assert piece["status"] == "plant_soiled"
    life.move_piece(db, ACTOR, tag, "repair_send")
    life.move_piece(db, ACTOR, tag, "repair_return")
    with pytest.raises(ValidationError, match="retirement reason"):
        life.move_piece(db, ACTOR, tag, "retire", note="because")
    piece = life.move_piece(db, ACTOR, tag, "retire", note="worn_out")
    assert piece["status"] == "retired"
    assert piece["retirement_reason"] == "worn_out"
    assert piece["retired_on"]


def test_lost_then_found_closes_loss(db: Database, fleet: None) -> None:
    tag = "SHT-000001"
    life.move_piece(
        db,
        ACTOR,
        tag,
        "deliver",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-02T10:00",
    )
    life.move_piece(db, ACTOR, tag, "mark_lost", scanned_at="2027-02-01T10:00")
    loss = db.query_one("SELECT * FROM piece_losses")
    assert loss is not None
    assert loss["days_missing"] == 30
    assert loss["replacement_cents"] == 2400
    piece = life.move_piece(
        db, ACTOR, tag, "found", plant_code="NORTH", scanned_at="2027-02-03T10:00"
    )
    assert piece["status"] == "plant_soiled"
    loss = db.query_one("SELECT * FROM piece_losses")
    assert loss is not None and loss["status"] == "recovered"


def test_site_scan_needs_customer(db: Database, fleet: None) -> None:
    with pytest.raises(ValidationError, match="customer"):
        life.move_piece(db, ACTOR, "SHT-000001", "deliver", site_code="north")


def test_delivery_context_resolves_customer(db: Database, fleet: None) -> None:
    from linenloop.deliveries import plan_delivery

    make_contract(db)
    plan_delivery(db, ACTOR, "D-1", "C-1", "2027-01-04")
    piece = life.move_piece(db, ACTOR, "SHT-000001", "deliver", delivery_code="D-1")
    assert piece["customer_code"] == "HTL-01"
    assert piece["delivery_code"] == "D-1"
