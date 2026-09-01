"""Attire catalogue, ensembles, members, seasons and quoting."""

from __future__ import annotations

from datetime import date

import pytest

from attire_seed import attire_world, catalogue, member_and_season
from conftest import ACTOR
from linenloop import (
    attire_ensembles,
    attire_garments,
    attire_members,
    attire_seasons,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_garment_terms_and_detail(db: Database) -> None:
    catalogue(db)
    dress = attire_garments.garment_detail(db, "DRESS-1")
    assert dress["daily_rate_cents"] == 8_000
    assert dress["deposit_bps"] == 5000
    assert dress["cleaning_buffer_days"] == 2
    assert dress["hires"] == 0 and dress["revenue_cents"] == 0
    dresses = attire_garments.list_garments(db, category_name="dress", size_label="10")
    assert [row["code"] for row in dresses] == ["DRESS-1"]


def test_garment_refuses_impossible_terms(db: Database) -> None:
    with pytest.raises(ConflictError, match="must not exceed replacement"):
        attire_garments.add_garment(
            db, ACTOR, "X-1", "Overpriced", "dress", "10", 50_000, 40_000, "2027-01-01"
        )
    with pytest.raises(ValidationError, match="category"):
        attire_garments.add_garment(
            db, ACTOR, "X-2", "Odd", "spacesuit", "10", 100, 1_000, "2027-01-01"
        )
    with pytest.raises(ValidationError, match="cleaning buffer"):
        attire_garments.add_garment(
            db,
            ACTOR,
            "X-3",
            "Slow",
            "dress",
            "10",
            100,
            1_000,
            "2027-01-01",
            cleaning_buffer_days=8,
        )


def test_garment_status_guards(db: Database) -> None:
    catalogue(db)
    with pytest.raises(StateError, match="only through dispatch or return"):
        attire_garments.set_garment_status(db, ACTOR, "SUIT-1", "hired")
    attire_garments.set_garment_status(db, ACTOR, "SUIT-1", "repair")
    back = attire_garments.set_garment_status(db, ACTOR, "SUIT-1", "available")
    assert back["status"] == "available"
    attire_garments.set_garment_status(db, ACTOR, "SUIT-1", "retired")
    with pytest.raises(StateError, match="cannot move"):
        attire_garments.set_garment_status(db, ACTOR, "SUIT-1", "available")


def test_ensemble_completeness_and_replacement(db: Database) -> None:
    catalogue(db)
    pirate = attire_ensembles.ensemble_detail(db, "PIRATE")
    assert pirate["complete"] is True
    assert pirate["required_pieces"] == 2
    assert pirate["replacement_cents"] == 41_000
    assert pirate["blocking_pieces"] == []
    attire_garments.set_garment_status(db, ACTOR, "COAT-1", "repair")
    report = attire_ensembles.completeness(db, "PIRATE")
    assert report["complete"] is False
    assert report["blocking_pieces"] == ["COAT-1"]


def test_ensemble_activation_needs_two_required_pieces(db: Database) -> None:
    catalogue(db)
    attire_ensembles.add_ensemble(db, ACTOR, "SOLO", "One piece", "costume", 1_000)
    attire_ensembles.add_piece(db, ACTOR, "SOLO", "SUIT-1", "suit")
    with pytest.raises(StateError, match="at least two required pieces"):
        attire_ensembles.set_ensemble_status(db, ACTOR, "SOLO", "active")
    with pytest.raises(ConflictError, match="already has garment"):
        attire_ensembles.add_piece(db, ACTOR, "SOLO", "SUIT-1", "other")


def test_member_tier_credits_and_upgrade(db: Database) -> None:
    member_and_season(db)
    member = attire_members.member_detail(db, "MEM-1", as_of="2027-12-02")
    assert member["discount_bps"] == 1000
    assert member["credits_balance_cents"] == 7_500
    assert member["days_to_expiry"] == 30
    attire_members.add_credits(db, ACTOR, "MEM-1", 1_000, "goodwill")
    upgraded = attire_members.set_member_tier(db, ACTOR, "MEM-1", "platinum")
    # Platinum opening is 20,000; the upgrade grants the 12,500 gap.
    assert upgraded["discount_bps"] == 1500
    assert upgraded["credits_balance_cents"] == 7_500 + 1_000 + 12_500
    assert upgraded["credits_granted_cents"] == 21_000
    with pytest.raises(StateError, match="already platinum"):
        attire_members.set_member_tier(db, ACTOR, "MEM-1", "platinum")


def test_season_guardrails_and_overlap(db: Database) -> None:
    member_and_season(db)
    with pytest.raises(ValidationError, match="peak uplift"):
        attire_seasons.add_season(db, ACTOR, "GREED", "Too much", "2027-06-01", "2027-06-30", 5001)
    with pytest.raises(ConflictError, match="already covers dress"):
        attire_seasons.add_season(
            db,
            ACTOR,
            "PROM-2",
            "Overlap",
            "2027-05-15",
            "2027-06-15",
            1000,
            category_name="dress",
        )
    # An all-category season may overlap a category season; the
    # category season wins the quote for dresses.
    attire_seasons.add_season(db, ACTOR, "SUMMER", "Summer", "2027-05-01", "2027-08-31", 500)
    season = attire_seasons.applicable_season(db, "dress", date(2027, 5, 10))
    assert season is not None and season["code"] == "PROM"


def test_quote_prices_peak_member_and_credits_exactly(db: Database) -> None:
    attire_world(db)
    quote = attire_seasons.quote_hire(
        db,
        "2027-05-10",
        "2027-05-12",
        garment_code="DRESS-1",
        member_code="MEM-1",
        credits_requested_cents=5_000,
    )
    assert quote["days"] == 3
    assert quote["base_cents"] == 24_000
    assert quote["uplift_cents"] == 6_000
    assert quote["gross_cents"] == 30_000
    assert quote["discount_cents"] == 3_000
    assert quote["credits_used_cents"] == 5_000
    assert quote["net_cents"] == 22_000
    assert quote["deposit_cents"] == 20_000
    assert quote["season_code"] == "PROM"


def test_quote_refusals(db: Database) -> None:
    attire_world(db)
    with pytest.raises(ConflictError, match="exceed the member balance"):
        attire_seasons.quote_hire(
            db,
            "2027-05-10",
            "2027-05-12",
            garment_code="DRESS-1",
            member_code="MEM-1",
            credits_requested_cents=7_501,
        )
    with pytest.raises(ValidationError, match="exactly one"):
        attire_seasons.quote_hire(db, "2027-05-10", "2027-05-12")
    with pytest.raises(ValidationError, match="90-day maximum"):
        attire_seasons.quote_hire(db, "2027-01-01", "2027-12-31", garment_code="DRESS-1")
    ensemble_quote = attire_seasons.quote_hire(
        db, "2027-10-30", "2027-10-31", ensemble_code="PIRATE"
    )
    assert ensemble_quote["base_cents"] == 15_000
    assert ensemble_quote["deposit_cents"] == 20_500
    assert ensemble_quote["replacement_cents"] == 41_000
