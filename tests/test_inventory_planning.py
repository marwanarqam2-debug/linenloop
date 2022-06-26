"""Reorder maths, usage stats, suggestions and drafted orders."""

from __future__ import annotations

import math

import pytest

from conftest import ACTOR, Cli, make_chemco, make_plant
from linenloop import consumables, inventory_planning, purchase_orders
from linenloop.db import Database
from linenloop.errors import ConflictError


def test_reorder_plan_and_eoq_arithmetic() -> None:
    plan = inventory_planning.reorder_plan(100.0, 20.0, 5, 95)
    assert plan.lead_time_demand == 500.0
    assert plan.safety_stock == pytest.approx(1.645 * 20 * math.sqrt(5), abs=0.1)
    assert plan.reorder_point == math.ceil(500 + plan.safety_stock)
    assert inventory_planning.economic_order_quantity(10000, 5000, 250) == 633
    assert inventory_planning.economic_order_quantity(0, 5000, 250) == 0
    with pytest.raises(ConflictError, match="must not be negative"):
        inventory_planning.reorder_plan(-1, 0, 5)


@pytest.fixture()
def low_stock(db: Database) -> None:
    make_plant(db)
    make_chemco(db)
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 3000, total_cost_cents=600, plant_code="NORTH"
    )
    with db.write():
        db.execute("UPDATE consumables SET reorder_level = 5000 WHERE code = 'DET-ALK'")


def test_suggestions_and_drafted_orders(db: Database, low_stock: None) -> None:
    suggestions = inventory_planning.purchase_suggestions(db, "NORTH")
    assert len(suggestions) == 1
    row = suggestions[0]
    assert row["supplier_code"] == "CHEMCO"
    assert row["packs"] >= 1
    assert row["estimated_cost_cents"] == row["packs"] * 5000
    drafted = inventory_planning.draft_suggested_orders(db, ACTOR, "PO-AUTO", "NORTH")
    assert drafted[0]["purchase_order_code"] == "PO-AUTO-1"
    order = purchase_orders.get_purchase_order(db, "PO-AUTO-1")
    assert order["status"] == "draft"
    assert order["lines"] == 1
    stats = inventory_planning.usage_stats(db, "DET-ALK", days=30)
    assert stats["total_issued"] == 0
    assert stats["daily_mean"] == 0


def test_planning_cli(cli: Cli) -> None:
    cli.ok("consumable", "add", "--code", "DET-ALK", "--name", "Alkali", "--category", "chemical")
    cli.ok("consumable", "suggest")
    cli.ok("consumable", "usage", "DET-ALK", "--days", "30")
