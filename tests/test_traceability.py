"""Traceability: batch forward trace, site presence, dwell, staleness."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant, seed_customer_item
from linenloop import laundry, pieces, traceability
from linenloop import piece_lifecycle as life
from linenloop.db import Database
from linenloop.sites import add_site


@pytest.fixture()
def traced(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    add_site(db, ACTOR, "HTL-01", "annex", "Annex")
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 4, plant_code="NORTH")
    laundry.create_batch(db, ACTOR, "WB-1", "standard", capacity_grams=100000, plant_code="NORTH")
    for tag in ("SHT-000001", "SHT-000002", "SHT-000003"):
        life.move_piece(
            db, ACTOR, tag, "wash_start", batch_code="WB-1", scanned_at="2027-01-02T07:00"
        )
        life.move_piece(
            db, ACTOR, tag, "wash_finish", batch_code="WB-1", scanned_at="2027-01-02T09:00"
        )
    life.move_piece(
        db,
        ACTOR,
        "SHT-000001",
        "deliver",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-03T10:00",
    )
    life.move_piece(
        db,
        ACTOR,
        "SHT-000002",
        "deliver",
        customer_code="HTL-01",
        site_code="annex",
        scanned_at="2027-01-03T11:00",
    )
    # SHT-000003 stays on the shelf; SHT-000004 never washed.


def test_batch_pieces_and_forward_trace(db: Database, traced: None) -> None:
    rows = traceability.batch_pieces(db, "WB-1")
    assert [row["tag"] for row in rows] == ["SHT-000001", "SHT-000002", "SHT-000003"]
    trace = {row["tag"]: row for row in traceability.batch_forward_trace(db, "WB-1")}
    assert trace["SHT-000001"]["site_code"] == "north"
    assert trace["SHT-000002"]["site_code"] == "annex"
    assert trace["SHT-000003"]["delivered_at"] is None
    assert trace["SHT-000003"]["current_status"] == "plant_clean"


def test_co_washed_pieces(db: Database, traced: None) -> None:
    rows = traceability.co_washed_pieces(db, "SHT-000001")
    assert [row["tag"] for row in rows] == ["SHT-000002", "SHT-000003"]
    assert traceability.co_washed_pieces(db, "SHT-000004") == []


def test_site_pieces_on_reconstructs_presence(db: Database, traced: None) -> None:
    assert traceability.site_pieces_on(db, "HTL-01", "north", "2027-01-02") == []
    rows = traceability.site_pieces_on(db, "HTL-01", "north", "2027-01-03")
    assert [row["tag"] for row in rows] == ["SHT-000001"]
    life.move_piece(
        db,
        ACTOR,
        "SHT-000001",
        "collect",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-06T09:00",
    )
    # Still present on the 5th in the reconstruction, gone by the 6th.
    assert len(traceability.site_pieces_on(db, "HTL-01", "north", "2027-01-05")) == 1
    assert traceability.site_pieces_on(db, "HTL-01", "north", "2027-01-06") == []


def test_customer_exposure_links_batch(db: Database, traced: None) -> None:
    rows = traceability.customer_exposure(db, "HTL-01", "2027-01-01", "2027-01-31")
    assert len(rows) == 2
    assert all(row["last_batch_code"] == "WB-1" for row in rows)
    assert traceability.customer_exposure(db, "HTL-01", "2027-02-01", "2027-02-28") == []


def test_dwell_and_turnaround(db: Database, traced: None) -> None:
    life.move_piece(
        db,
        ACTOR,
        "SHT-000001",
        "collect",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-07T10:00",
    )
    life.move_piece(
        db, ACTOR, "SHT-000001", "receive_soiled", plant_code="NORTH", scanned_at="2027-01-07T16:00"
    )
    laundry.create_batch(db, ACTOR, "WB-2", "standard", capacity_grams=100000, plant_code="NORTH")
    life.move_piece(
        db, ACTOR, "SHT-000001", "wash_start", batch_code="WB-2", scanned_at="2027-01-08T07:00"
    )
    life.move_piece(
        db, ACTOR, "SHT-000001", "wash_finish", batch_code="WB-2", scanned_at="2027-01-09T10:00"
    )
    dwell = traceability.dwell_report(db, "2027-01-01", "2027-01-31")
    assert dwell[0]["visits"] == 1
    assert dwell[0]["average_dwell_days"] == 4.0
    turnaround = traceability.turnaround_report(db, "2027-01-01", "2027-01-31")
    assert turnaround[0]["cycles"] == 1
    assert turnaround[0]["average_turnaround_days"] == 2.0


def test_stale_pieces(db: Database, traced: None) -> None:
    rows = traceability.stale_pieces(db, "2027-03-01", days=30)
    tags = [row["tag"] for row in rows]
    assert "SHT-000004" in tags  # never scanned after commissioning
    assert "SHT-000001" in tags
    assert traceability.stale_pieces(db, "2027-01-10", days=30) == []
