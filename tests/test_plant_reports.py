"""Plant reports over a small two-plant operation."""

from __future__ import annotations

from conftest import ACTOR, make_item
from linenloop.db import Database
from linenloop.inventory import move_stock, receive_stock
from linenloop.machines import add_machine
from linenloop.plant_reports import (
    machine_cycles,
    plant_capacity,
    repair_yield,
    stock_ageing,
    transfer_performance,
)
from linenloop.plants import add_plant
from linenloop.repair_execution import complete_repair_order, record_repair_work, start_repair
from linenloop.repairs import add_repair_line, create_repair_order, inspect_repair_line
from linenloop.transfer_execution import dispatch_transfer, receive_transfer
from linenloop.transfers import (
    add_transfer_line,
    create_transfer,
)


def _seed(db: Database) -> None:
    make_item(db, weight_grams=500)
    add_plant(db, ACTOR, "NORTH", "North", daily_capacity_grams=100000)
    add_plant(db, ACTOR, "SOUTH", "South")
    add_machine(db, ACTOR, "W-1", "NORTH", "Washer", "washer", 60000)
    receive_stock(db, ACTOR, "SHT-Q", 200, plant_code="NORTH")
    create_transfer(db, ACTOR, "TR-1", "NORTH", "SOUTH")
    add_transfer_line(db, ACTOR, "TR-1", "SHT-Q", 50)
    dispatch_transfer(db, ACTOR, "TR-1")
    receive_transfer(db, ACTOR, "TR-1", received={"SHT-Q": 47}, damaged={"SHT-Q": 3})
    move_stock(db, ACTOR, "SHT-Q", "plant", "repair", 10, plant_code="NORTH")
    create_repair_order(db, ACTOR, "RO-1", plant_code="NORTH", opened_on="2027-02-02")
    add_repair_line(db, ACTOR, "RO-1", "SHT-Q", 10)
    inspect_repair_line(db, ACTOR, "RO-1", "SHT-Q", repairable=6, condemned=4)
    start_repair(db, ACTOR, "RO-1")
    record_repair_work(db, ACTOR, "RO-1", "SHT-Q", repaired=6)
    complete_repair_order(db, ACTOR, "RO-1")


def test_plant_reports(db: Database) -> None:
    _seed(db)
    capacity = {row["plant_code"]: row for row in plant_capacity(db, "2027-02-01", "2027-02-28")}
    assert capacity["NORTH"]["machines"] == 1
    assert capacity["NORTH"]["capacity_grams"] == 100000 * 28
    assert capacity["SOUTH"]["utilisation_bps"] is None  # never declared
    lanes = transfer_performance(db, "2020-01-01", "2030-01-01")
    assert lanes[0]["received_pieces"] == 47
    assert lanes[0]["damage_bps"] == 600
    assert lanes[0]["outstanding_pieces"] == 0
    yields = repair_yield(db, "2027-02-01", "2027-02-28")
    assert yields[0]["condemn_bps"] == 4000
    assert yields[0]["repair_bps"] == 6000
    cycles = machine_cycles(db, "2027-02-01", "2027-02-28")
    assert cycles[0]["machine_code"] == "W-1"
    assert cycles[0]["load_factor_bps"] is None
    ageing = stock_ageing(db)
    assert any(row["location"] == "repair" and row["plant_code"] == "SOUTH" for row in ageing)


def test_plant_report_cli(cli) -> None:  # type: ignore[no-untyped-def]
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    for name in ("plant-capacity", "transfer-performance", "repair-yield", "machine-cycles"):
        assert (
            cli("report", name, "--period-start", "2027-02-01", "--period-end", "2027-02-28") == 0
        )
    cli.ok("report", "stock-ageing")
