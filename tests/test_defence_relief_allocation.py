"""Stockpiles, relief operations and exact shortage allocation."""

from __future__ import annotations

import pytest

from defence_seed import ACTOR, REVIEWER, relief
from linenloop import defence_allocation, defence_relief, defence_stockpiles
from linenloop.db import Database
from linenloop.errors import StateError


def test_split_exact_weighted_largest_remainder() -> None:
    # Claims 500 vs 100 over 100 pieces: 83.33/16.67, remainder to B.
    assert defence_allocation.split_exact(100, [("FLOOD-1", 100, 5), ("STORM-1", 100, 1)]) == {
        "FLOOD-1": 83,
        "STORM-1": 17,
    }
    # Equal claims, odd piece: tie breaks by code, deterministically.
    assert defence_allocation.split_exact(3, [("B-OP", 10, 1), ("A-OP", 10, 1)]) == {
        "A-OP": 2,
        "B-OP": 1,
    }
    # A capped claim frees pieces for the rest.
    assert defence_allocation.split_exact(100, [("A-OP", 10, 5), ("B-OP", 100, 1)]) == {
        "A-OP": 10,
        "B-OP": 90,
    }
    # Plenty of stock: everyone full, nothing invented.
    assert defence_allocation.split_exact(500, [("A-OP", 10, 5), ("B-OP", 20, 1)]) == {
        "A-OP": 10,
        "B-OP": 20,
    }
    assert defence_allocation.split_exact(0, [("A-OP", 10, 1)]) == {"A-OP": 0}


def test_allocation_run_reserves_and_marks_demands(db: Database) -> None:
    relief(db)
    run = defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    assert run["available"] == 100
    assert run["total_allocated"] == 100
    assert run["shortfall_pieces"] == 100
    assert run["has_shortfall"] is True
    lines = {line["op_code"]: line["allocated"] for line in run["lines"]}
    assert lines == {"FLOOD-1": 83, "STORM-1": 17}
    stockpile = defence_stockpiles.get_stockpile(db, "REG-1")
    assert stockpile["on_hand_pieces"] == 100
    assert stockpile["reserved_pieces"] == 100
    assert stockpile["lines"][0]["available"] == 0
    flood = defence_relief.get_relief_op(db, "FLOOD-1")
    assert flood["allocated_pieces"] == 83
    assert flood["delivered_pieces"] == 0
    assert flood["shortfall_pieces"] == 17
    # A second run sees nothing available.
    with pytest.raises(StateError, match="no BLANKET available"):
        defence_allocation.run_allocation(db, ACTOR, "ALLOC-2", "REG-1", "BLANKET", "2027-05-03")


def test_allocation_dispatch_segregated_and_exact(db: Database) -> None:
    relief(db)
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    with pytest.raises(StateError, match="another operator"):
        defence_allocation.dispatch_allocation(db, ACTOR, "ALLOC-1", "2027-05-04")
    done = defence_allocation.dispatch_allocation(db, REVIEWER, "ALLOC-1", "2027-05-04")
    assert done["status"] == "dispatched"
    stockpile = defence_stockpiles.get_stockpile(db, "REG-1")
    assert stockpile["on_hand_pieces"] == 0
    assert stockpile["reserved_pieces"] == 0
    flood = defence_relief.get_relief_op(db, "FLOOD-1")
    assert flood["delivered_pieces"] == 83
    assert flood["fill_bps"] == 8300
    movements = db.query(
        "SELECT kind, quantity, reference FROM defence_stockpile_movements ORDER BY id"
    )
    assert [(m["kind"], m["quantity"]) for m in movements] == [
        ("receipt", 100),
        ("issue", 100),
    ]
    assert movements[1]["reference"] == "ALLOC-1"


def test_allocation_cancel_releases_both_sides(db: Database) -> None:
    relief(db)
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    cancelled = defence_allocation.cancel_allocation(db, ACTOR, "ALLOC-1")
    assert cancelled["status"] == "cancelled"
    stockpile = defence_stockpiles.get_stockpile(db, "REG-1")
    assert stockpile["reserved_pieces"] == 0
    assert defence_relief.get_relief_op(db, "FLOOD-1")["allocated_pieces"] == 0
    # The stock can be allocated afresh after cancellation.
    rerun = defence_allocation.run_allocation(
        db, ACTOR, "ALLOC-2", "REG-1", "BLANKET", "2027-05-04"
    )
    assert rerun["total_allocated"] == 100


def test_stockpile_capacity_and_availability_guards(db: Database) -> None:
    relief(db)
    stockpile = defence_stockpiles.get_stockpile(db, "REG-1")
    assert stockpile["fill_bps"] == 5000
    assert stockpile["shortfall_pieces"] == 100
    assert stockpile["value_cents"] == 100 * 1400
    with pytest.raises(StateError, match="will not fit"):
        defence_stockpiles.record_movement(
            db, ACTOR, "REG-1", "BLANKET", "receipt", 901, "2027-05-02"
        )
    with pytest.raises(StateError, match="available"):
        defence_stockpiles.record_movement(
            db, ACTOR, "REG-1", "BLANKET", "writeoff", 101, "2027-05-02"
        )
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    with pytest.raises(StateError, match="reserved"):
        defence_stockpiles.record_movement(db, ACTOR, "REG-1", "BLANKET", "issue", 1, "2027-05-03")


def test_relief_lifecycle_and_close_guard(db: Database) -> None:
    relief(db)
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    defence_relief.set_relief_status(db, ACTOR, "STORM-1", "demobilising")
    with pytest.raises(StateError, match="never dispatched"):
        defence_relief.set_relief_status(db, ACTOR, "STORM-1", "closed")
    defence_allocation.dispatch_allocation(db, REVIEWER, "ALLOC-1", "2027-05-04")
    closed = defence_relief.set_relief_status(db, ACTOR, "STORM-1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError, match="demands are frozen"):
        defence_relief.add_relief_demand(db, ACTOR, "STORM-1", "SHEET-D", 10)
    with pytest.raises(StateError, match="cannot move"):
        defence_relief.set_relief_status(db, ACTOR, "FLOOD-1", "closed")


def test_allocation_needs_live_demand(db: Database) -> None:
    relief(db)
    defence_stockpiles.set_stockpile_line(db, ACTOR, "REG-1", "SHEET-D", 50)
    defence_stockpiles.record_movement(db, ACTOR, "REG-1", "SHEET-D", "receipt", 50, "2027-05-02")
    with pytest.raises(StateError, match="no mobilising or active"):
        defence_allocation.run_allocation(db, ACTOR, "ALLOC-9", "REG-1", "SHEET-D", "2027-05-03")
