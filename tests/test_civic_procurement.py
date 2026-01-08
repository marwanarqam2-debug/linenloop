"""Procurement lots: weighted scoring, compliance and award."""

from __future__ import annotations

import pytest

from civic_seed import SECOND, civic_world, evaluated_lot
from conftest import ACTOR
from linenloop import civic_procurement
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_weights_must_sum_to_10000(db: Database) -> None:
    civic_world(db)
    with pytest.raises(ValidationError, match="weights sum to 9000 bps, not 10000"):
        civic_procurement.add_lot(
            db,
            ACTOR,
            "LOT-X",
            "Bad weights",
            "CNCL-01",
            "laundry",
            1_000_000,
            6000,
            "2027-05-31",
            quality_weight_bps=3000,
        )
    with pytest.raises(ValidationError, match="price always counts"):
        civic_procurement.add_lot(
            db,
            ACTOR,
            "LOT-Y",
            "No price",
            "CNCL-01",
            "laundry",
            1_000_000,
            0,
            "2027-05-31",
            quality_weight_bps=10000,
        )


def test_weighted_scoring_exact(db: Database) -> None:
    civic_world(db)
    evaluated_lot(db)
    lot = civic_procurement.get_lot(db, "LOT-1")
    bids = {bid["code"]: bid for bid in lot["bids"]}
    # Lowest compliant price 1500000: B scores 10000 on price,
    # A scores 1500000/1800000 = 8333 bps.
    assert bids["BID-B"]["price_score_bps"] == 10000
    assert bids["BID-A"]["price_score_bps"] == 8333
    # B: (10000*6000 + 6000*3000 + 9000*1000) / 10000 = 8700.
    assert bids["BID-B"]["total_score_bps"] == 8700
    # A: (8333*6000 + 8000*3000 + 6000*1000) / 10000 = 7999.8 -> 8000.
    assert bids["BID-A"]["total_score_bps"] == 8000
    assert bids["BID-B"]["rank_no"] == 1
    assert bids["BID-A"]["rank_no"] == 2
    # The cheapest bid was non-compliant: unscored, unranked, and it
    # does not set the price-score denominator.
    assert bids["BID-C"]["rank_no"] == 0
    assert bids["BID-C"]["total_score_bps"] == 0
    assert lot["status"] == "evaluating"


def test_award_second_person_top_ranked_only(db: Database) -> None:
    civic_world(db)
    evaluated_lot(db)
    with pytest.raises(ConflictError, match="second person"):
        civic_procurement.award_lot(db, ACTOR, "LOT-1", "BID-B", "2027-06-10")
    with pytest.raises(ConflictError, match="not the top-ranked compliant bid"):
        civic_procurement.award_lot(db, SECOND, "LOT-1", "BID-A", "2027-06-10")
    lot = civic_procurement.award_lot(db, SECOND, "LOT-1", "BID-B", "2027-06-10")
    assert lot["status"] == "awarded"
    assert lot["awarded_bid_code"] == "BID-B"
    assert lot["awarded_cents"] == 1_500_000
    assert lot["saving_cents"] == 500_000
    assert lot["saving_bps"] == 2500
    bids = {bid["code"]: bid["status"] for bid in lot["bids"]}
    assert bids == {"BID-A": "loser", "BID-B": "winner", "BID-C": "non_compliant"}


def test_bid_guards(db: Database) -> None:
    civic_world(db)
    civic_procurement.add_lot(
        db,
        ACTOR,
        "LOT-2",
        "Second lot",
        "CNCL-01",
        "packs",
        500_000,
        10000,
        "2027-05-31",
    )
    with pytest.raises(StateError, match="bids need an open lot"):
        civic_procurement.add_bid(
            db,
            ACTOR,
            "BID-D",
            "LOT-2",
            "SUP-D",
            "Supplier D",
            400_000,
            "2027-05-20",
        )
    civic_procurement.move_lot(db, ACTOR, "LOT-2", "open")
    with pytest.raises(ValidationError, match="after lot LOT-2 closed"):
        civic_procurement.add_bid(
            db,
            ACTOR,
            "BID-D",
            "LOT-2",
            "SUP-D",
            "Supplier D",
            400_000,
            "2027-06-01",
        )
    civic_procurement.add_bid(
        db, ACTOR, "BID-D", "LOT-2", "SUP-D", "Supplier D", 400_000, "2027-05-20"
    )
    with pytest.raises(ConflictError, match="already has live bid BID-D"):
        civic_procurement.add_bid(
            db,
            ACTOR,
            "BID-E",
            "LOT-2",
            "SUP-D",
            "Supplier D again",
            390_000,
            "2027-05-21",
        )
    with pytest.raises(StateError, match="no compliant bids"):
        civic_procurement.move_lot(db, ACTOR, "LOT-2", "evaluate", on="2027-06-05")


def test_reevaluation_is_deterministic(db: Database) -> None:
    civic_world(db)
    evaluated_lot(db)
    first = [
        (bid["code"], bid["total_score_bps"], bid["rank_no"])
        for bid in civic_procurement.get_lot(db, "LOT-1")["bids"]
    ]
    civic_procurement.move_lot(db, ACTOR, "LOT-1", "evaluate", on="2027-06-06")
    second = [
        (bid["code"], bid["total_score_bps"], bid["rank_no"])
        for bid in civic_procurement.get_lot(db, "LOT-1")["bids"]
    ]
    assert first == second
