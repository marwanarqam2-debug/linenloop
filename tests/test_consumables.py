"""Consumables: balances, FIFO issue costing, reorder cover."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import consumables
from linenloop.db import Database
from linenloop.errors import ConflictError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(
        db,
        ACTOR,
        "DET-ALK",
        "Alkali detergent",
        "chemical",
        unit="ml",
        reorder_level=5000,
        safety_stock=2000,
        hazard_class="corrosive",
    )


def test_receive_issue_and_fifo_cost(db: Database, seeded: None) -> None:
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 25000, total_cost_cents=5000, plant_code="NORTH", reference="GR-1"
    )
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 25000, total_cost_cents=6000, plant_code="NORTH", reference="GR-2"
    )
    assert consumables.balance(db, "DET-ALK", "NORTH") == 50000
    issued = consumables.issue_consumable(
        db, ACTOR, "DET-ALK", 30000, plant_code="NORTH", reason="wash dosing"
    )
    # 25L at 50.00 then 5L at 60.00/25L = 50.00 + 12.00.
    assert issued["issue_cost_cents"] == 6200
    assert issued["on_hand"] == 20000
    with pytest.raises(ConflictError, match="negative"):
        consumables.issue_consumable(db, ACTOR, "DET-ALK", 20001, plant_code="NORTH")
    movements = consumables.list_movements(db, "DET-ALK")
    assert [m["delta"] for m in movements] == [-30000, 25000, 25000]


def test_adjust_and_reorder_report(db: Database, seeded: None) -> None:
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 4000, total_cost_cents=800, plant_code="NORTH"
    )
    consumables.issue_consumable(db, ACTOR, "DET-ALK", 1000, plant_code="NORTH")
    rows = consumables.reorder_report(db, "NORTH")
    assert len(rows) == 1
    assert rows[0]["on_hand"] == 3000
    assert rows[0]["shortfall"] == 2000
    assert rows[0]["days_cover"] == 84.0
    assert rows[0]["below_safety_stock"] is False
    adjusted = consumables.adjust_consumable(
        db, ACTOR, "DET-ALK", -2500, plant_code="NORTH", reason="spillage"
    )
    assert adjusted["on_hand"] == 500
    assert consumables.reorder_report(db, "NORTH")[0]["below_safety_stock"] is True
    listed = consumables.list_consumables(db, category="chemical", plant_code="NORTH")
    assert listed[0]["on_hand"] == 500


def test_consumable_and_dosing_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.ok(
        "consumable",
        "add",
        "--code",
        "DET-ALK",
        "--name",
        "Alkali",
        "--category",
        "chemical",
        "--reorder-level",
        "5000",
    )
    assert cli("consumable", "reorder", "--plant", "NORTH") == 1
    cli.ok(
        "consumable",
        "receive",
        "DET-ALK",
        "--quantity",
        "25000",
        "--cost",
        "50.00",
        "--plant",
        "NORTH",
    )
    cli.ok("consumable", "reorder", "--plant", "NORTH")
    cli.ok(
        "dosing",
        "rule",
        "--program",
        "standard",
        "--consumable",
        "DET-ALK",
        "--quantity-per-kg",
        "8",
        "--minimum",
        "200",
    )
    cli.ok("dosing", "rules", "--program", "standard")
    cli.ok("consumable", "issue", "DET-ALK", "--quantity", "1000", "--plant", "NORTH")
    cli.ok("consumable", "movements", "--code", "DET-ALK")
    cli.ok("dosing", "forecast")
