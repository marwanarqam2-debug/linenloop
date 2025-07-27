"""Capacity auctions: bids, uniform-price clearing, settlement."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import market_auctions, market_bids, market_settlement
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from market_seed import bid, market_world, open_lot


def test_oversubscribed_lot_clears_at_marginal_price(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 3000, 260)
    bid(db, "BID-2", "HTL-02", 3000, 240)
    bid(db, "BID-3", "HTL-03", 1000, 220)
    cleared = market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    # 7000 demanded against 5000 capacity: BID-1 fills, BID-2 is the
    # marginal bid filling 2000, BID-3 is rejected. Everyone pays 240c.
    assert cleared["clearing_cents"] == 240
    assert cleared["allocated_pieces"] == 5000
    assert cleared["gross_cents"] == 5000 * 240
    allocations = {row["bid_code"]: row for row in cleared["allocations"]}
    assert allocations["BID-1"]["status"] == "allocated"
    assert allocations["BID-1"]["amount_cents"] == 720000
    assert allocations["BID-2"]["status"] == "partial"
    assert allocations["BID-2"]["allocated_pieces"] == 2000
    assert allocations["BID-2"]["amount_cents"] == 480000
    assert allocations["BID-3"]["status"] == "rejected"
    assert allocations["BID-3"]["amount_cents"] == 0


def test_undersubscribed_lot_clears_at_reserve(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 1000, 300)
    cleared = market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    assert cleared["clearing_cents"] == 210  # the reserve, not the bid
    assert cleared["gross_cents"] == 210000


def test_bid_below_reserve_refused(db: Database) -> None:
    market_world(db)
    open_lot(db)
    with pytest.raises(ValidationError, match="below lot LOT-1 reserve"):
        bid(db, "BID-1", "HTL-01", 100, 209)
    assert market_bids.list_bids(db, "LOT-1") == []


def test_bid_over_capacity_refused(db: Database) -> None:
    market_world(db)
    open_lot(db)
    with pytest.raises(ValidationError, match="over-allocation refused"):
        bid(db, "BID-1", "HTL-01", 5001, 260)


def test_one_live_bid_per_customer_and_withdrawal(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 100, 260)
    with pytest.raises(ConflictError, match="already has live bid"):
        bid(db, "BID-2", "HTL-01", 200, 270)
    market_bids.withdraw_bid(db, ACTOR, "BID-1")
    bid(db, "BID-2", "HTL-01", 200, 270)
    with pytest.raises(StateError):
        market_bids.withdraw_bid(db, ACTOR, "BID-1")


def test_bids_need_open_lot_and_live_customer(db: Database) -> None:
    market_world(db)
    market_auctions.add_lot(db, ACTOR, "LOT-9", "NORTH", "2027-06-01", "06:00", "14:00", 100, 210)
    with pytest.raises(StateError, match="bids need an open lot"):
        bid(db, "BID-1", "HTL-01", 10, 260, lot="LOT-9")
    with pytest.raises(ValidationError, match="after lot"):
        open_lot(db, "LOT-2")
        market_bids.place_bid(db, ACTOR, "BID-2", "LOT-2", "HTL-01", 10, 260, "2027-06-02")


def test_clearing_empty_lot_allocates_nothing(db: Database) -> None:
    market_world(db)
    open_lot(db)
    cleared = market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    assert cleared["allocated_pieces"] == 0
    assert cleared["clearing_cents"] == 210
    with pytest.raises(StateError, match="nothing to settle"):
        market_settlement.settle_lot(db, ACTOR, "LOT-1", "2027-05-26", "SET")


def test_settlement_fee_apportioned_exactly(db: Database) -> None:
    market_world(db)
    # Reserve 100c, fee 333 bps: amounts 200c and 100c, gross 300c,
    # fee pool round(300 * 333 / 10000) = 10c, split 7/3 by largest
    # remainder (exact shares 6.67 and 3.33).
    market_auctions.add_lot(
        db,
        ACTOR,
        "LOT-1",
        "NORTH",
        "2027-06-01",
        "06:00",
        "14:00",
        10,
        100,
        fee_bps=333,
    )
    market_auctions.open_lot(db, ACTOR, "LOT-1", "2027-05-20")
    bid(db, "BID-1", "HTL-01", 2, 150)
    bid(db, "BID-2", "HTL-02", 1, 150)
    market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    settled = market_settlement.settle_lot(db, ACTOR, "LOT-1", "2027-05-26", "SET")
    assert settled["gross_cents"] == 300
    assert settled["fee_cents"] == 10
    assert settled["net_cents"] == 290
    rows = {row["bid_code"]: row for row in settled["settlements"]}
    assert rows["BID-1"]["fee_cents"] == 7
    assert rows["BID-1"]["net_cents"] == 193
    assert rows["BID-2"]["fee_cents"] == 3
    assert rows["BID-2"]["net_cents"] == 97
    assert sum(row["fee_cents"] for row in rows.values()) == 10
    assert sum(row["net_cents"] for row in rows.values()) == 290
    with pytest.raises(StateError, match="settlement needs a cleared lot"):
        market_settlement.settle_lot(db, ACTOR, "LOT-1", "2027-05-27", "SET")


def test_settlement_of_cleared_lot_totals(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 3000, 260)
    bid(db, "BID-2", "HTL-02", 3000, 240)
    market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    settled = market_settlement.settle_lot(db, ACTOR, "LOT-1", "2027-05-26", "SET")
    # Gross 1,200,000c at 250 bps fee is 30,000c, split 18,000/12,000.
    assert settled["fee_cents"] == 30000
    assert settled["net_cents"] == 1170000
    listed = market_settlement.list_settlements(db, "LOT-1")
    assert [row["code"] for row in listed] == ["SET-BID-1", "SET-BID-2"]
    assert market_auctions.get_lot(db, "LOT-1")["status"] == "settled"


def test_cancel_rejects_live_bids(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 100, 260)
    cancelled = market_auctions.cancel_lot(db, ACTOR, "LOT-1", "2027-05-22")
    assert cancelled["status"] == "cancelled"
    assert market_bids.get_bid(db, "BID-1")["status"] == "rejected"
    with pytest.raises(StateError, match="clearing needs an open lot"):
        market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")


def test_lot_window_and_open_date_guards(db: Database) -> None:
    market_world(db)
    with pytest.raises(ValidationError, match="window end"):
        market_auctions.add_lot(
            db, ACTOR, "LOT-1", "NORTH", "2027-06-01", "14:00", "06:00", 100, 210
        )
    market_auctions.add_lot(db, ACTOR, "LOT-1", "NORTH", "2027-06-01", "06:00", "14:00", 100, 210)
    with pytest.raises(StateError, match="cannot open"):
        market_auctions.open_lot(db, ACTOR, "LOT-1", "2027-06-02")


def test_auction_report_aggregates(db: Database) -> None:
    market_world(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 3000, 260)
    bid(db, "BID-2", "HTL-02", 3000, 240)
    market_bids.clear_lot(db, ACTOR, "LOT-1", "2027-05-25")
    market_settlement.settle_lot(db, ACTOR, "LOT-1", "2027-05-26", "SET")
    report = market_settlement.auction_report(db, "2027-06-01", "2027-06-30", "NORTH")
    assert report["lots"] == 1
    assert report["capacity_pieces"] == 5000
    assert report["allocated_pieces"] == 5000
    assert report["utilisation_bps"] == 10000
    assert report["gross_cents"] == 1200000
    assert report["settled_gross_cents"] == 1200000
    assert report["average_clearing_cents"] == 240
    assert report["by_status"] == [{"status": "settled", "lots": 1}]
