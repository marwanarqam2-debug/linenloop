"""Life rules: limits, warnings, sweep behaviour, forecast."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant, seed_customer_item
from linenloop import piece_life, pieces
from linenloop import piece_lifecycle as life
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.sites import add_site


@pytest.fixture()
def fleet(db: Database) -> None:
    seed_customer_item(db)
    make_plant(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    pieces.register_piece(
        db, ACTOR, "OLD-1", "SHT-Q", plant_code="NORTH", commissioned_on="2026-01-01", wash_count=95
    )
    pieces.register_piece(
        db, ACTOR, "MID-1", "SHT-Q", plant_code="NORTH", commissioned_on="2026-07-01", wash_count=82
    )
    pieces.register_piece(
        db, ACTOR, "NEW-1", "SHT-Q", plant_code="NORTH", commissioned_on="2027-01-01", wash_count=3
    )
    pieces.register_piece(
        db,
        ACTOR,
        "OUT-1",
        "SHT-Q",
        plant_code="NORTH",
        commissioned_on="2026-01-01",
        wash_count=120,
    )
    life.move_piece(
        db,
        ACTOR,
        "OUT-1",
        "deliver",
        customer_code="HTL-01",
        site_code="north",
        scanned_at="2027-01-02T10:00",
    )
    piece_life.set_life_rule(
        db, ACTOR, "SHT-Q", max_washes=100, max_age_days=400, warn_washes=80, warn_age_days=330
    )


def test_rule_validation(db: Database, fleet: None) -> None:
    with pytest.raises(ValidationError, match="needs"):
        piece_life.set_life_rule(db, ACTOR, "SHT-Q")
    with pytest.raises(ValidationError, match="below max"):
        piece_life.set_life_rule(db, ACTOR, "SHT-Q", max_washes=50, warn_washes=50)
    assert piece_life.get_life_rule(db, "SHT-Q")["max_washes"] == 100
    assert len(piece_life.list_life_rules(db)) == 1


def test_due_and_approaching(db: Database, fleet: None) -> None:
    due = {row["tag"] for row in piece_life.due_for_retirement(db, "2027-02-01")}
    # OLD-1 age 396d <400 and 95 washes: not due. OUT-1 wash limit hit.
    assert due == {"OUT-1"}
    due_later = {row["tag"] for row in piece_life.due_for_retirement(db, "2027-03-01")}
    assert due_later == {"OLD-1", "OUT-1"}  # OLD-1 crosses 400 days
    approaching = {row["tag"] for row in piece_life.approaching_limit(db, "2027-02-01")}
    assert "MID-1" in approaching
    assert "NEW-1" not in approaching
    assert "OUT-1" not in approaching  # already due, not merely approaching


def test_sweep_retires_at_plant_flags_at_customer(db: Database, fleet: None) -> None:
    result = piece_life.retirement_sweep(db, ACTOR, "2027-03-01")
    retired = {row["tag"]: row["reason"] for row in result["retired"]}  # type: ignore[union-attr]
    flagged = {row["tag"] for row in result["flagged_at_customer"]}  # type: ignore[union-attr]
    assert retired == {"OLD-1": "age_limit"}
    assert flagged == {"OUT-1"}
    assert pieces.get_piece(db, "OLD-1")["status"] == "retired"
    assert pieces.get_piece(db, "OUT-1")["status"] == "at_customer"


def test_age_profile_and_wash_distribution(db: Database, fleet: None) -> None:
    profile = piece_life.age_profile(db, "2027-02-01")
    assert profile[0]["pieces"] == 4
    assert profile[0]["days_366_730"] == 2
    assert profile[0]["days_0_90"] == 1
    distribution = piece_life.wash_distribution(db, bucket=50)
    buckets = {row["bucket_from"]: row["pieces"] for row in distribution}
    assert buckets == {0: 1, 50: 2, 100: 1}


def test_replacement_forecast(db: Database, fleet: None) -> None:
    rows = piece_life.replacement_forecast(db, "2027-02-01", horizon_days=90)
    assert rows[0]["item_code"] == "SHT-Q"
    # OUT-1 already due; OLD-1 age limit 2027-02-05; MID-1 wash rate
    # projects past the horizon or inside it depending on rate.
    assert int(rows[0]["pieces_due"]) >= 2  # type: ignore[arg-type]
    assert rows[0]["earliest_due"] <= "2027-02-01"  # type: ignore[operator]
    assert int(rows[0]["replacement_cents"]) == 2400 * int(rows[0]["pieces_due"])  # type: ignore[arg-type]
    one_day = piece_life.replacement_forecast(db, "2027-02-01", horizon_days=1)
    assert one_day[0]["pieces_due"] == 1  # only the already-due OUT-1


def test_missing_rule_is_state_error(db: Database) -> None:
    seed_customer_item(db)
    with pytest.raises(StateError, match="no life rule"):
        piece_life.get_life_rule(db, "SHT-Q")
