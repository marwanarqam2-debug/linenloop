"""Inter-plant transfers: dispatch, partial receipt, damage, loss, return."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import pool_balance, receive_stock
from linenloop.plants import add_plant
from linenloop.transfers import (
    add_transfer_line,
    cancel_transfer,
    create_transfer,
    dispatch_transfer,
    get_transfer,
    list_transfer_lines,
    list_transfers,
    open_transfers,
    receive_transfer,
    return_transfer,
    write_off_transfer_loss,
)


@pytest.fixture()
def two_plants(db: Database) -> Database:
    make_item(db)
    make_item(db, code="TWL-B", name="Bath towel", category="towel")
    add_plant(db, ACTOR, "NORTH", "North")
    add_plant(db, ACTOR, "SOUTH", "South")
    receive_stock(db, ACTOR, "SHT-Q", 200, plant_code="NORTH")
    receive_stock(db, ACTOR, "TWL-B", 50, plant_code="NORTH")
    return db


def test_full_transfer_cycle(two_plants: Database) -> None:
    db = two_plants
    create_transfer(db, ACTOR, "TR-1", "NORTH", "SOUTH", scheduled_on="2027-02-01")
    add_transfer_line(db, ACTOR, "TR-1", "SHT-Q", 80)
    add_transfer_line(db, ACTOR, "TR-1", "SHT-Q", 20)
    add_transfer_line(db, ACTOR, "TR-1", "TWL-B", 10)
    dispatched = dispatch_transfer(db, ACTOR, "TR-1")
    assert dispatched["status"] == "in_transit"
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 100
    assert pool_balance(db, "SHT-Q", "transit", plant_code="SOUTH") == 100
    assert open_transfers(db, "SOUTH")[0]["outstanding_pieces"] == 110
    received = receive_transfer(db, ACTOR, "TR-1")
    assert received["status"] == "received"
    assert received["outstanding_pieces"] == 0
    assert pool_balance(db, "SHT-Q", "plant", plant_code="SOUTH") == 100
    assert pool_balance(db, "SHT-Q", "transit", plant_code="SOUTH") == 0
    assert open_transfers(db) == []


def test_partial_receipt_damage_and_loss(two_plants: Database) -> None:
    db = two_plants
    create_transfer(db, ACTOR, "TR-2", "NORTH", "SOUTH")
    add_transfer_line(db, ACTOR, "TR-2", "SHT-Q", 60)
    dispatch_transfer(db, ACTOR, "TR-2")
    partial = receive_transfer(db, ACTOR, "TR-2", received={"SHT-Q": 40}, damaged={"SHT-Q": 5})
    assert partial["status"] == "partially_received"
    assert partial["outstanding_pieces"] == 15
    assert pool_balance(db, "SHT-Q", "repair", plant_code="SOUTH") == 5
    with pytest.raises(ConflictError, match="exceeds 15 outstanding"):
        receive_transfer(db, ACTOR, "TR-2", received={"SHT-Q": 16})
    with pytest.raises(ValidationError, match="no line"):
        receive_transfer(db, ACTOR, "TR-2", received={"TWL-B": 1})
    closed = write_off_transfer_loss(db, ACTOR, "TR-2", {"SHT-Q": 15}, reason="van short")
    assert closed["status"] == "received"
    line = list_transfer_lines(db, "TR-2")[0]
    assert (line["received_quantity"], line["damaged_quantity"], line["lost_quantity"]) == (
        40,
        5,
        15,
    )
    assert pool_balance(db, "SHT-Q", "retired") == 15


def test_return_sends_transit_stock_home(two_plants: Database) -> None:
    db = two_plants
    create_transfer(db, ACTOR, "TR-3", "NORTH", "SOUTH")
    add_transfer_line(db, ACTOR, "TR-3", "SHT-Q", 30)
    dispatch_transfer(db, ACTOR, "TR-3")
    receive_transfer(db, ACTOR, "TR-3", received={"SHT-Q": 10})
    returned = return_transfer(db, ACTOR, "TR-3")
    assert returned["status"] == "returned"
    assert returned["outstanding_pieces"] == 0
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 190
    assert pool_balance(db, "SHT-Q", "plant", plant_code="SOUTH") == 10
    assert list_transfer_lines(db, "TR-3")[0]["returned_quantity"] == 20


def test_transfer_guards(two_plants: Database) -> None:
    db = two_plants
    with pytest.raises(ValidationError, match="must differ"):
        create_transfer(db, ACTOR, "TR-X", "NORTH", "NORTH")
    create_transfer(db, ACTOR, "TR-4", "NORTH", "SOUTH")
    with pytest.raises(StateError, match="no lines"):
        dispatch_transfer(db, ACTOR, "TR-4")
    add_transfer_line(db, ACTOR, "TR-4", "SHT-Q", 500)
    with pytest.raises(ConflictError, match="insufficient"):
        dispatch_transfer(db, ACTOR, "TR-4")
    # Failed dispatch rolled back: still planned, stock untouched.
    assert get_transfer(db, "TR-4")["status"] == "planned"
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 200
    assert cancel_transfer(db, ACTOR, "TR-4")["status"] == "cancelled"
    with pytest.raises(StateError, match="only planned"):
        cancel_transfer(db, ACTOR, "TR-4")
    assert [t["code"] for t in list_transfers(db, status="cancelled")] == ["TR-4"]
    assert list_transfers(db, plant_code="SOUTH")


def test_transfer_cli(cli, capsys) -> None:  # type: ignore[no-untyped-def]
    cli.add_item()
    assert cli("plant", "add", "--code", "NORTH", "--name", "North") == 0
    assert cli("plant", "add", "--code", "SOUTH", "--name", "South") == 0
    assert cli("stock", "receive", "--item", "SHT-Q", "--quantity", "90", "--plant", "NORTH") == 0
    assert (
        cli(
            "transfer",
            "create",
            "--code",
            "TR-1",
            "--from",
            "NORTH",
            "--to",
            "SOUTH",
            "--on",
            "2027-02-01",
            "--driver",
            "Jo",
        )
        == 0
    )
    assert cli("transfer", "line", "TR-1", "--item", "SHT-Q", "--quantity", "50") == 0
    assert cli("transfer", "dispatch", "TR-1") == 0
    assert cli("transfer", "open") == 1  # outstanding pieces: negative answer
    capsys.readouterr()
    assert cli("transfer", "receive", "TR-1", "--received", "SHT-Q=45", "--damaged", "SHT-Q=2") == 0
    assert cli("transfer", "loss", "TR-1", "--lost", "SHT-Q=3", "--reason", "short") == 0
    assert cli("transfer", "open") == 0
    assert cli("transfer", "show", "TR-1") == 0
    assert "status=received" in capsys.readouterr().out
    assert cli("transfer", "lines", "TR-1") == 0
    assert cli("transfer", "list", "--plant", "SOUTH") == 0
    assert cli("transfer", "cancel", "TR-1") == 2
