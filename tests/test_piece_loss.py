"""Loss attribution: candidates, declaration, write-off, recovery."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant, seed_customer_item
from linenloop import piece_lifecycle as life
from linenloop import piece_loss, pieces
from linenloop.db import Database
from linenloop.errors import StateError
from linenloop.sites import add_site


@pytest.fixture()
def out(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    pieces.register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 5, plant_code="NORTH")
    for tag in ("SHT-000001", "SHT-000002", "SHT-000003"):
        life.move_piece(
            db,
            ACTOR,
            tag,
            "deliver",
            customer_code="HTL-01",
            site_code="north",
            scanned_at="2027-01-02T10:00",
        )
    life.move_piece(
        db,
        ACTOR,
        "SHT-000003",
        "collect",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-20T10:00",
    )


def test_candidates_and_declaration(db: Database, out: None) -> None:
    assert piece_loss.loss_candidates(db, "2027-01-20", days=45) == []
    candidates = piece_loss.loss_candidates(db, "2027-03-01", days=45)
    assert [row["tag"] for row in candidates] == ["SHT-000001", "SHT-000002"]
    assert candidates[0]["days_unseen"] == 57
    result = piece_loss.declare_losses(db, ACTOR, "2027-03-01", days=45)
    assert result["declared"] == 2
    assert result["replacement_cents"] == 4800
    assert pieces.get_piece(db, "SHT-000001")["status"] == "lost"
    # Declaring again finds nothing new.
    assert piece_loss.declare_losses(db, ACTOR, "2027-03-02", days=45)["declared"] == 0


def test_attribution_and_recovery(db: Database, out: None) -> None:
    piece_loss.declare_losses(db, ACTOR, "2027-03-01", days=45)
    rows = piece_loss.loss_attribution(db, "2027-03-01", "2027-03-31")
    assert rows[0]["customer_code"] == "HTL-01"
    assert rows[0]["losses"] == 2
    assert rows[0]["delivered_pieces"] == 0  # deliveries were in January
    january = piece_loss.loss_attribution(db, "2027-01-01", "2027-01-31")
    assert january == []
    life.move_piece(
        db, ACTOR, "SHT-000001", "found", plant_code="NORTH", scanned_at="2027-03-05T09:00"
    )
    report = piece_loss.recovery_report(db)
    assert report["declared_total"] == 2
    assert report["recovered"] == 1
    assert report["recovery_rate_percent"] == 50.0
    assert report["value_at_risk_cents"] == 2400


def test_write_off(db: Database, out: None) -> None:
    piece_loss.declare_losses(db, ACTOR, "2027-03-01", days=45)
    piece = piece_loss.write_off_loss(db, ACTOR, "SHT-000002", on="2027-04-01")
    assert piece["status"] == "retired"
    assert piece["retirement_reason"] == "lost_write_off"
    losses = piece_loss.list_losses(db, status="written_off")
    assert [row["tag"] for row in losses] == ["SHT-000002"]
    with pytest.raises(StateError, match="not lost"):
        piece_loss.write_off_loss(db, ACTOR, "SHT-000004")


def test_customer_position(db: Database, out: None) -> None:
    rows = piece_loss.customer_piece_position(db, "HTL-01")
    assert rows[0]["pieces"] == 2
    assert rows[0]["replacement_cents"] == 4800
    assert rows[0]["site_code"] == "north"
