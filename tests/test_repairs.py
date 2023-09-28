"""Repair orders: reservation, inspection, bench work, costing, outcomes."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop import repair_execution, repairs
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import move_stock, pool_balance, receive_stock
from linenloop.plants import add_plant


@pytest.fixture()
def bench(db: Database) -> Database:
    make_item(db)  # replacement 2400
    add_plant(db, ACTOR, "NORTH", "North")
    receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    move_stock(db, ACTOR, "SHT-Q", "plant", "repair", 20, plant_code="NORTH")
    return db


def test_full_repair_cycle_and_costing(bench: Database) -> None:
    db = bench
    order = repairs.create_repair_order(
        db,
        ACTOR,
        "RO-1",
        plant_code="NORTH",
        opened_on="2027-02-01",
        labour_rate_cents_per_hour=3000,
    )
    assert order["status"] == "open"
    repairs.add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 20)
    backlog = repairs.repair_backlog(db, "NORTH")
    assert backlog[0]["reserved_pieces"] == 20
    repairs.inspect_repair_line(
        db, ACTOR, "RO-1", "SHT-Q", repairable=12, condemned=5, return_as_is=3
    )
    repair_execution.start_repair(db, ACTOR, "RO-1")
    repair_execution.record_repair_work(
        db, ACTOR, "RO-1", "SHT-Q", labour_minutes=90, parts_cents=600, repaired=12
    )
    done = repair_execution.complete_repair_order(db, ACTOR, "RO-1")
    assert done["status"] == "completed"
    # 90 minutes at 3000/hr = 4500, plus 600 parts.
    assert done["labour_cents"] == 4500
    assert done["total_cost_cents"] == 5100
    assert pool_balance(db, "SHT-Q", "repair", plant_code="NORTH") == 0
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 92
    assert pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 3
    assert pool_balance(db, "SHT-Q", "retired") == 5
    line = repairs.list_repair_lines(db, "RO-1")[0]
    assert line["unit_repair_cents"] == 425
    assert line["uneconomic"] is False
    summary = repairs.repair_cost_summary(db, "2027-02-01", "2027-02-28")
    assert summary[0]["total_cost_cents"] == 5100
    assert summary[0]["condemned_pieces"] == 5


def test_reservation_cannot_exceed_repair_pool(bench: Database) -> None:
    db = bench
    repairs.create_repair_order(db, ACTOR, "RO-1", plant_code="NORTH")
    repairs.add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 15)
    repairs.create_repair_order(db, ACTOR, "RO-2", plant_code="NORTH")
    with pytest.raises(ConflictError, match="already reserved"):
        repairs.add_repair_line(db, ACTOR, "RO-2", "SHT-Q", 6)
    repairs.add_repair_line(db, ACTOR, "RO-2", "SHT-Q", 5)
    repair_execution.cancel_repair_order(db, ACTOR, "RO-2")
    # Cancelling releases the reservation for the next order.
    repairs.create_repair_order(db, ACTOR, "RO-3", plant_code="NORTH")
    repairs.add_repair_line(db, ACTOR, "RO-3", "SHT-Q", 5)


def test_inspection_and_completion_guards(bench: Database) -> None:
    db = bench
    repairs.create_repair_order(db, ACTOR, "RO-1", plant_code="NORTH")
    repairs.add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 10)
    with pytest.raises(StateError, match="inspect before"):
        repair_execution.start_repair(db, ACTOR, "RO-1")
    with pytest.raises(ValidationError, match="at least one"):
        repairs.inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q")
    with pytest.raises(ConflictError, match="uninspected"):
        repairs.inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=11)
    repairs.inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=8)
    repair_execution.start_repair(db, ACTOR, "RO-1")
    with pytest.raises(ConflictError, match="judged repairable"):
        repair_execution.record_repair_work(db, ACTOR, "RO-1", "SHT-Q", repaired=9)
    repair_execution.record_repair_work(db, ACTOR, "RO-1", "SHT-Q", repaired=8)
    with pytest.raises(StateError, match="inspect the rest"):
        repair_execution.complete_repair_order(db, ACTOR, "RO-1")
    repairs.inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", condemned=2)
    assert repair_execution.complete_repair_order(db, ACTOR, "RO-1")["status"] == "completed"
    assert [o["code"] for o in repairs.list_repair_orders(db, status="completed")] == ["RO-1"]


def test_uneconomic_repair_is_flagged(bench: Database) -> None:
    db = bench
    repairs.create_repair_order(
        db, ACTOR, "RO-9", plant_code="NORTH", labour_rate_cents_per_hour=6000
    )
    repairs.add_repair_line(db, ACTOR, "RO-9", "SHT-Q", 2)
    repairs.inspect_repair_line(db, ACTOR, "RO-9", "SHT-Q", repairable=2)
    repair_execution.start_repair(db, ACTOR, "RO-9")
    # 60 minutes at 6000/hr for 2 pieces = 3000 each, over 70% of 2400.
    repair_execution.record_repair_work(db, ACTOR, "RO-9", "SHT-Q", labour_minutes=60, repaired=2)
    line = repairs.list_repair_lines(db, "RO-9")[0]
    assert line["unit_repair_cents"] == 3000
    assert line["uneconomic"] is True


def test_repair_cli(cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_item()
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.ok("stock", "receive", "--item", "SHT-Q", "--quantity", "50", "--plant", "NORTH")
    assert (
        cli(
            "stock",
            "move",
            "--item",
            "SHT-Q",
            "--from",
            "plant",
            "--to",
            "repair",
            "--quantity",
            "10",
            "--plant",
            "NORTH",
        )
        == 0
    )
    assert (
        cli(
            "repair",
            "create",
            "--code",
            "RO-1",
            "--plant",
            "NORTH",
            "--opened-on",
            "2027-02-01",
            "--labour-rate",
            "30.00",
        )
        == 0
    )
    cli.ok("repair", "line", "RO-1", "--item", "SHT-Q", "--quantity", "10")
    assert cli("repair", "backlog", "--plant", "NORTH") == 1
    assert (
        cli(
            "repair",
            "inspect",
            "RO-1",
            "--item",
            "SHT-Q",
            "--repairable",
            "7",
            "--condemned",
            "2",
            "--return-as-is",
            "1",
        )
        == 0
    )
    cli.ok("repair", "start", "RO-1")
    assert (
        cli(
            "repair",
            "work",
            "RO-1",
            "--item",
            "SHT-Q",
            "--labour-minutes",
            "60",
            "--parts",
            "4.00",
            "--repaired",
            "7",
        )
        == 0
    )
    cli.ok("repair", "complete", "RO-1")
    capsys.readouterr()
    cli.ok("repair", "show", "RO-1")
    assert "total_cost_cents=34.00" in capsys.readouterr().out
    cli.ok("repair", "lines", "RO-1")
    cli.ok("repair", "list", "--plant", "NORTH")
    cli.ok("repair", "costs", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
    cli.ok("repair", "backlog")
