"""Plants: registry, defaulting, and the close guards."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop import plants
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.inventory import receive_stock
from linenloop.migrations import MIGRATIONS


def test_first_plant_is_default_and_second_is_not(db: Database) -> None:
    north = plants.add_plant(db, ACTOR, "NORTH", "North plant", daily_capacity_grams=5000000)
    south = plants.add_plant(db, ACTOR, "SOUTH", "South plant")
    assert north["is_default"] == 1
    assert south["is_default"] == 0
    assert plants.default_plant(db)["code"] == "NORTH"  # type: ignore[index]
    moved = plants.set_default_plant(db, ACTOR, "SOUTH")
    assert moved["is_default"] == 1
    assert plants.get_plant(db, "NORTH")["is_default"] == 0


def test_make_default_on_create_clears_previous(db: Database) -> None:
    plants.add_plant(db, ACTOR, "NORTH", "North")
    plants.add_plant(db, ACTOR, "SOUTH", "South", make_default=True)
    assert [p["code"] for p in plants.list_plants(db) if p["is_default"]] == ["SOUTH"]


def test_duplicate_code_and_bad_coordinates_refused(db: Database) -> None:
    plants.add_plant(db, ACTOR, "NORTH", "North")
    with pytest.raises(ConflictError, match="already exists"):
        plants.add_plant(db, ACTOR, "NORTH", "Again")
    with pytest.raises(StateError, match="together"):
        plants.add_plant(db, ACTOR, "EAST", "East", latitude=51.5)
    with pytest.raises(ValidationError, match="latitude"):
        plants.add_plant(db, ACTOR, "EAST", "East", latitude=91.0, longitude=0.0)
    with pytest.raises(NotFoundError):
        plants.get_plant(db, "WEST")


def test_status_transitions_and_paused_plant_takes_no_work(db: Database) -> None:
    plants.add_plant(db, ACTOR, "NORTH", "North")
    with pytest.raises(StateError, match="already active"):
        plants.set_plant_status(db, ACTOR, "NORTH", "active")
    plants.set_plant_status(db, ACTOR, "NORTH", "paused")
    with pytest.raises(StateError, match="paused"):
        plants.require_active_plant(db, "NORTH")
    assert plants.resolve_plant_id(db, "NORTH", required_active=False) > 0
    assert plants.resolve_plant_id(db, None) == 0
    plants.set_plant_status(db, ACTOR, "NORTH", "closed")
    with pytest.raises(StateError, match="cannot move"):
        plants.set_plant_status(db, ACTOR, "NORTH", "active")
    assert plants.default_plant(db) is None


def test_closing_a_plant_holding_stock_is_refused(db: Database) -> None:
    make_item(db)
    plants.add_plant(db, ACTOR, "NORTH", "North")
    receive_stock(db, ACTOR, "SHT-Q", 10, plant_code="NORTH")
    with pytest.raises(ConflictError, match="still holds 10"):
        plants.set_plant_status(db, ACTOR, "NORTH", "closed")
    rows = plants.plant_stock(db, "NORTH")
    assert rows[0]["pieces"] == 10
    assert rows[0]["plant_code"] == "NORTH"


def test_legacy_unassigned_stock_still_reports(db: Database) -> None:
    make_item(db)
    receive_stock(db, ACTOR, "SHT-Q", 40)
    rows = plants.plant_stock(db)
    assert rows == [
        {
            "plant_code": "-",
            "location": "plant",
            "pieces": 40,
            "weight_grams": 0,
            "items": 1,
        }
    ]


def test_migration_8_preserves_existing_balances() -> None:
    # Build a v7 database by hand, then migrate: balances must survive
    # into the unassigned pool rather than vanish in the table rebuild.
    database = Database(":memory:")
    database.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    for version, script in MIGRATIONS:
        if version > 7:
            break
        for statement in script.split(";\n"):
            if statement.strip():
                database.execute(statement)
    database.execute("INSERT INTO schema_version VALUES (7)")
    database.execute(
        "INSERT INTO items (code, name, category, rental_cents, replacement_cents, created_at)"
        " VALUES ('SHT-Q', 'Sheet', 'sheet', 185, 2400, '2027-01-01')"
    )
    database.execute(
        "INSERT INTO stock_balances (item_id, location, customer_id, quantity)"
        " VALUES (1, 'plant', 0, 25)"
    )
    database.execute("COMMIT")
    assert database.migrate() == MIGRATIONS[-1][0]
    row = database.query_one("SELECT plant_id, quantity FROM stock_balances")
    assert row == {"plant_id": 0, "quantity": 25}
    database.close()


def test_stock_pools_are_per_plant(db: Database) -> None:
    from linenloop.inventory import list_movements, move_stock, pool_balance

    make_item(db)
    plants.add_plant(db, ACTOR, "NORTH", "North")
    plants.add_plant(db, ACTOR, "SOUTH", "South")
    receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    receive_stock(db, ACTOR, "SHT-Q", 30, plant_code="SOUTH")
    receive_stock(db, ACTOR, "SHT-Q", 5)
    assert pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 100
    assert pool_balance(db, "SHT-Q", "plant", plant_code="SOUTH") == 30
    assert pool_balance(db, "SHT-Q", "plant") == 5
    move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 40, plant_code="NORTH")
    assert pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 40
    assert pool_balance(db, "SHT-Q", "wash", plant_code="SOUTH") == 0
    with pytest.raises(ConflictError, match="insufficient"):
        move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 31, plant_code="SOUTH")
    movement = list_movements(db, "SHT-Q")[0]
    assert movement["from_plant_code"] == "NORTH"
    assert movement["to_plant_code"] == "NORTH"
    summary = {(r["plant_code"], r["location"]): r["pieces"] for r in plants.plant_stock(db)}
    assert summary[("NORTH", "plant")] == 60
    assert summary[("-", "plant")] == 5


def test_plant_cli_round_trip(cli, capsys) -> None:  # type: ignore[no-untyped-def]
    import json

    cli.add_item()
    assert cli("plant", "add", "--code", "NORTH", "--name", "North plant") == 0
    assert cli("plant", "add", "--code", "SOUTH", "--name", "South plant") == 0
    assert cli("stock", "receive", "--item", "SHT-Q", "--quantity", "80", "--plant", "NORTH") == 0
    capsys.readouterr()
    assert cli("--json", "plant", "stock", "--code", "NORTH") == 0
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["pieces"] == 80
    assert cli("plant", "items", "NORTH") == 0
    assert "item_code=SHT-Q" in capsys.readouterr().out
    assert cli("plant", "set-default", "SOUTH") == 0
    assert cli("plant", "pause", "SOUTH") == 0
    # A paused plant refuses new stock through the CLI too.
    assert cli("stock", "receive", "--item", "SHT-Q", "--quantity", "1", "--plant", "SOUTH") == 2
    assert cli("plant", "list") == 0
    assert cli("plant", "show", "NORTH") == 0
    assert cli("plant", "close", "NORTH") == 2  # still holds stock


def test_contract_and_delivery_inherit_plant(db: Database) -> None:
    from conftest import make_contract, make_customer
    from linenloop.deliveries import (
        add_delivery_line,
        complete_delivery,
        dispatch_delivery,
        pick_delivery,
        plan_delivery,
    )
    from linenloop.inventory import pool_balance

    make_customer(db)
    make_item(db)
    plants.add_plant(db, ACTOR, "NORTH", "North")
    plants.add_plant(db, ACTOR, "SOUTH", "South")
    contract = make_contract(db)  # no plant named: default plant serves it
    assert contract["plant_code"] == "NORTH"
    receive_stock(db, ACTOR, "SHT-Q", 150, plant_code="NORTH")
    from linenloop.inventory import move_stock

    move_stock(
        db,
        ACTOR,
        "SHT-Q",
        "plant",
        "customer",
        50,
        customer_code="HTL-01",
        plant_code="NORTH",
    )
    delivery = plan_delivery(db, ACTOR, "D-1", "C-1", "2027-02-01")
    assert delivery["plant_code"] == "NORTH"
    add_delivery_line(db, ACTOR, "D-1", "SHT-Q", "deliver", 60)
    add_delivery_line(db, ACTOR, "D-1", "SHT-Q", "collect", 50)
    pick_delivery(db, ACTOR, "D-1")
    assert pool_balance(db, "SHT-Q", "transit", plant_code="NORTH") == 60
    dispatch_delivery(db, ACTOR, "D-1")
    complete_delivery(db, ACTOR, "D-1", collected={"SHT-Q": 48}, damaged={"SHT-Q": 3})
    assert pool_balance(db, "SHT-Q", "wash", plant_code="NORTH") == 45
    assert pool_balance(db, "SHT-Q", "repair", plant_code="NORTH") == 3
    assert pool_balance(db, "SHT-Q", "plant", plant_code="SOUTH") == 0


def test_export_round_trip_includes_plants_and_machines(db: Database) -> None:
    from linenloop.machines import add_machine
    from linenloop.portability import EXPORT_VERSION, export_snapshot, import_snapshot

    make_item(db)
    plants.add_plant(db, ACTOR, "NORTH", "North")
    add_machine(db, ACTOR, "W-1", "NORTH", "Washer", "washer", 60000)
    receive_stock(db, ACTOR, "SHT-Q", 25, plant_code="NORTH")
    snapshot = export_snapshot(db)
    assert snapshot["version"] == EXPORT_VERSION == 9
    assert snapshot["plants"][0]["code"] == "NORTH"
    assert snapshot["stock_balances"][0]["plant_id"] == snapshot["plants"][0]["id"]
    fresh = Database(":memory:")
    fresh.migrate()
    result = import_snapshot(fresh, ACTOR, snapshot)
    assert result["failures"] == []
    assert plants.plant_stock(fresh, "NORTH")[0]["pieces"] == 25
    fresh.close()


def test_doctor_checks_new_accounting(db: Database) -> None:
    from linenloop.health import health_report

    plants.add_plant(db, ACTOR, "NORTH", "North")
    report = health_report(db)
    names = {check["name"]: check["status"] for check in report["checks"]}
    assert names["transfer_accounting"] == "ok"
    assert names["repair_accounting"] == "ok"
    assert names["default_plant"] == "ok"
    assert names["open_downtime"] == "ok"
    assert report["counts"]["plants"] == 1
