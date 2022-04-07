"""Repair orders: reservation, inspection, bench work, costing, outcomes."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import move_stock, pool_balance, receive_stock
from linenloop.plants import add_plant
from linenloop.repairs import (
    add_repair_line,
    cancel_repair_order,
    complete_repair_order,
    create_repair_order,
    inspect_repair_line,
    list_repair_lines,
    list_repair_orders,
    record_repair_work,
    repair_backlog,
    repair_cost_summary,
    start_repair,
)


@pytest.fixture()
def bench(db: Database) -> Database:
    make_item(db)  # replacement 2400
    add_plant(db, ACTOR, "NORTH", "North")
    receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    move_stock(db, ACTOR, "SHT-Q", "plant", "repair", 20, plant_code="NORTH")
    return db


def test_full_repair_cycle_and_costing(bench: Database) -> None:
    db = bench
    order = create_repair_order(
        db,
        ACTOR,
        "RO-1",
        plant_code="NORTH",
        opened_on="2027-02-01",
        labour_rate_cents_per_hour=3000,
    )
    assert order["status"] == "open"
    add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 20)
    backlog = repair_backlog(db, "NORTH")
    assert backlog[0]["reserved_pieces"] == 20
    inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=12, condemned=5, return_as_is=3)
    start_repair(db, ACTOR, "RO-1")
    record_repair_work(db, ACTOR, "RO-1", "SHT-Q", labour_minutes=90, parts_cents=600, repaired=12)
    done = complete_repair_order(db, ACTOR, "RO-1")
    assert done["status"] == "completed"
    # 90 minutes at 3000/hr = 4500, plus 600 parts.
    assert done["labour_cents"] == 4500
    assert done["total_cost_cents"] == 5100
    assert pool_balance(db, "SHT-Q", "repair", plant_code="NORTH") == 0
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 92
    assert pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 3
    assert pool_balance(db, "SHT-Q", "retired") == 5
    line = list_repair_lines(db, "RO-1")[0]
    assert line["unit_repair_cents"] == 425
    assert line["uneconomic"] is False
    summary = repair_cost_summary(db, "2027-02-01", "2027-02-28")
    assert summary[0]["total_cost_cents"] == 5100
    assert summary[0]["condemned_pieces"] == 5


def test_reservation_cannot_exceed_repair_pool(bench: Database) -> None:
    db = bench
    create_repair_order(db, ACTOR, "RO-1", plant_code="NORTH")
    add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 15)
    create_repair_order(db, ACTOR, "RO-2", plant_code="NORTH")
    with pytest.raises(ConflictError, match="already reserved"):
        add_repair_line(db, ACTOR, "RO-2", "SHT-Q", 6)
    add_repair_line(db, ACTOR, "RO-2", "SHT-Q", 5)
    cancel_repair_order(db, ACTOR, "RO-2")
    # Cancelling releases the reservation for the next order.
    create_repair_order(db, ACTOR, "RO-3", plant_code="NORTH")
    add_repair_line(db, ACTOR, "RO-3", "SHT-Q", 5)


def test_inspection_and_completion_guards(bench: Database) -> None:
    db = bench
    create_repair_order(db, ACTOR, "RO-1", plant_code="NORTH")
    add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 10)
    with pytest.raises(StateError, match="inspect before"):
        start_repair(db, ACTOR, "RO-1")
    with pytest.raises(ValidationError, match="at least one"):
        inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q")
    with pytest.raises(ConflictError, match="uninspected"):
        inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=11)
    inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=8)
    start_repair(db, ACTOR, "RO-1")
    with pytest.raises(ConflictError, match="judged repairable"):
        record_repair_work(db, ACTOR, "RO-1", "SHT-Q", repaired=9)
    record_repair_work(db, ACTOR, "RO-1", "SHT-Q", repaired=8)
    with pytest.raises(StateError, match="inspect the rest"):
        complete_repair_order(db, ACTOR, "RO-1")
    inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", condemned=2)
    assert complete_repair_order(db, ACTOR, "RO-1")["status"] == "completed"
    assert [o["code"] for o in list_repair_orders(db, status="completed")] == ["RO-1"]


def test_uneconomic_repair_is_flagged(bench: Database) -> None:
    db = bench
    create_repair_order(db, ACTOR, "RO-9", plant_code="NORTH", labour_rate_cents_per_hour=6000)
    add_repair_line(db, ACTOR, "RO-9", "SHT-Q", 2)
    inspect_repair_line(db, ACTOR, "RO-9", "SHT-Q", repairable=2)
    start_repair(db, ACTOR, "RO-9")
    # 60 minutes at 6000/hr for 2 pieces = 3000 each, over 70% of 2400.
    record_repair_work(db, ACTOR, "RO-9", "SHT-Q", labour_minutes=60, repaired=2)
    line = list_repair_lines(db, "RO-9")[0]
    assert line["unit_repair_cents"] == 3000
    assert line["uneconomic"] is True
