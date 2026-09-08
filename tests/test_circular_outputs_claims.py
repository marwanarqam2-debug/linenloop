"""Circular output batches and recycled-content claim conservation."""

from __future__ import annotations

import pytest

from circular_seed import SECOND, published_claim, shipped, verified_output
from conftest import ACTOR
from linenloop import circular_claims, circular_outputs
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_output_batch_net_and_yield_exact(db: Database) -> None:
    verified_output(db)
    detail = circular_outputs.output_detail(db, "OUT-1")
    assert detail["status"] == "verified"
    assert detail["net_grams"] == 400_000
    assert detail["yield_bps"] == 8000
    assert detail["contamination_bps"] == 476
    assert detail["claimed_grams"] == 0
    assert detail["unclaimed_grams"] == 400_000


def test_output_input_ceiling_and_mass_rules(db: Database) -> None:
    shipped(db)
    # 548,000 grams landed; drawing more input than that refuses.
    with pytest.raises(ConflictError, match="exceeds what arrived"):
        circular_outputs.add_output_batch(
            db,
            ACTOR,
            "OUT-X",
            "SHP-REC",
            "cotton",
            "2027-03-01",
            548_001,
            400_000,
            10_000,
            "EV-X",
        )
    with pytest.raises(ValidationError, match="does not create mass"):
        circular_outputs.add_output_batch(
            db,
            ACTOR,
            "OUT-X",
            "SHP-REC",
            "cotton",
            "2027-03-01",
            100_000,
            100_001,
            0,
            "EV-X",
        )
    with pytest.raises(ValidationError, match="below gross grams"):
        circular_outputs.add_output_batch(
            db,
            ACTOR,
            "OUT-X",
            "SHP-REC",
            "cotton",
            "2027-03-01",
            100_000,
            50_000,
            50_000,
            "EV-X",
        )
    with pytest.raises(StateError, match="only from the recycle stream"):
        circular_outputs.add_output_batch(
            db,
            ACTOR,
            "OUT-X",
            "SHP-REUSE",
            "cotton",
            "2027-03-01",
            100_000,
            50_000,
            1_000,
            "EV-X",
        )
    with pytest.raises(ConflictError, match="contains no wool"):
        circular_outputs.add_output_batch(
            db,
            ACTOR,
            "OUT-X",
            "SHP-REC",
            "wool",
            "2027-03-01",
            100_000,
            50_000,
            1_000,
            "EV-X",
        )


def test_output_decision_second_person_and_rejection_releases(db: Database) -> None:
    shipped(db)
    circular_outputs.add_output_batch(
        db,
        ACTOR,
        "OUT-9",
        "SHP-REC",
        "polyester",
        "2027-03-01",
        548_000,
        400_000,
        20_000,
        "EV-9",
    )
    with pytest.raises(ConflictError, match="second person"):
        circular_outputs.decide_output_batch(db, ACTOR, "OUT-9", "verified", "2027-03-02")
    with pytest.raises(ValidationError, match="needs a reason"):
        circular_outputs.decide_output_batch(db, SECOND, "OUT-9", "rejected", "2027-03-02")
    detail = circular_outputs.decide_output_batch(
        db, SECOND, "OUT-9", "rejected", "2027-03-02", reason="evidence mismatch"
    )
    assert detail["status"] == "rejected"
    assert detail["rejected"] is True
    # Input grams are released: a fresh batch may draw the full load.
    circular_outputs.add_output_batch(
        db,
        ACTOR,
        "OUT-10",
        "SHP-REC",
        "polyester",
        "2027-03-03",
        548_000,
        400_000,
        20_000,
        "EV-10",
    )


def test_claim_content_rate_and_publication(db: Database) -> None:
    published_claim(db)
    detail = circular_claims.claim_detail(db, "CLM-1")
    assert detail["status"] == "published"
    assert detail["content_bps"] == 3750
    assert detail["batch_claimed_grams"] == 300_000
    assert detail["batch_unclaimed_grams"] == 100_000
    assert circular_outputs.output_detail(db, "OUT-1")["unclaimed_grams"] == 100_000


def test_claim_never_exceeds_verified_output(db: Database) -> None:
    verified_output(db)
    # Two drafts each fit alone; verifying both would double-spend.
    for code in ("CLM-A", "CLM-B"):
        circular_claims.add_claim(
            db,
            ACTOR,
            code,
            "OUT-1",
            "recycled_content",
            "RANGE",
            "2027-04-01",
            "2027-06-30",
            500_000,
            300_000,
            "EV",
        )
    circular_claims.decide_claim(db, SECOND, "CLM-A", "verified", "2027-04-02")
    with pytest.raises(ConflictError, match="never exceed verified output"):
        circular_claims.decide_claim(db, SECOND, "CLM-B", "verified", "2027-04-02")
    detail = circular_claims.decide_claim(
        db, SECOND, "CLM-B", "rejected", "2027-04-03", reason="output exhausted"
    )
    assert detail["rejected"] is True


def test_claim_guards(db: Database) -> None:
    shipped(db)
    circular_outputs.add_output_batch(
        db,
        ACTOR,
        "OUT-1",
        "SHP-REC",
        "cotton",
        "2027-03-01",
        500_000,
        420_000,
        20_000,
        "EV-1",
    )
    with pytest.raises(StateError, match="only on verified output"):
        circular_claims.add_claim(
            db,
            ACTOR,
            "CLM-X",
            "OUT-1",
            "recycled_content",
            "RANGE",
            "2027-04-01",
            "2027-06-30",
            500_000,
            100_000,
            "EV",
        )
    circular_outputs.decide_output_batch(db, SECOND, "OUT-1", "verified", "2027-03-05")
    with pytest.raises(ValidationError, match="exceed product grams"):
        circular_claims.add_claim(
            db,
            ACTOR,
            "CLM-X",
            "OUT-1",
            "recycled_content",
            "RANGE",
            "2027-04-01",
            "2027-06-30",
            100_000,
            100_001,
            "EV",
        )
    with pytest.raises(ValidationError, match="exceed the batch net output"):
        circular_claims.add_claim(
            db,
            ACTOR,
            "CLM-X",
            "OUT-1",
            "fibre_to_fibre",
            "RANGE",
            "2027-04-01",
            "2027-06-30",
            900_000,
            400_001,
            "EV",
        )
    circular_claims.add_claim(
        db,
        ACTOR,
        "CLM-X",
        "OUT-1",
        "diversion",
        "RANGE",
        "2027-04-01",
        "2027-06-30",
        500_000,
        100_000,
        "EV",
    )
    with pytest.raises(ConflictError, match="second person"):
        circular_claims.decide_claim(db, ACTOR, "CLM-X", "verified", "2027-04-02")
    with pytest.raises(StateError, match="not verified"):
        circular_claims.publish_claim(db, ACTOR, "CLM-X", "2027-04-03")
