"""Dosing rules, batch dosing cost, shortage refusal, forecast."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item, make_plant
from linenloop import consumables, dosing, inventory, laundry
from linenloop.db import Database
from linenloop.errors import ConflictError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    make_item(db, weight_grams=650)
    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    consumables.add_consumable(db, ACTOR, "BLEACH", "Oxygen bleach", "chemical", unit="ml")
    consumables.receive_consumable(
        db, ACTOR, "DET-ALK", 25000, total_cost_cents=5000, plant_code="NORTH"
    )
    consumables.receive_consumable(
        db, ACTOR, "BLEACH", 10000, total_cost_cents=4000, plant_code="NORTH"
    )
    dosing.set_dosing_rule(db, ACTOR, "standard", "DET-ALK", 8, minimum_quantity=200)
    dosing.set_dosing_rule(db, ACTOR, "standard", "BLEACH", 4)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 200, plant_code="NORTH")
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 100, plant_code="NORTH")
    laundry.create_batch(db, ACTOR, "WB-1", "standard", capacity_grams=100000, plant_code="NORTH")
    laundry.add_batch_line(db, ACTOR, "WB-1", "SHT-Q", 100)


def test_dose_plan_uses_load_weight_and_floor(db: Database, seeded: None) -> None:
    plan = {row["consumable_code"]: row for row in dosing.batch_dose_plan(db, "WB-1")}
    # 100 sheets x 650g = 65kg; alkali 8ml/kg = 520ml, bleach 4ml/kg = 260ml.
    assert plan["DET-ALK"]["quantity"] == 520
    assert plan["BLEACH"]["quantity"] == 260
    assert all(row["sufficient"] for row in plan.values())


def test_dose_batch_issues_and_costs(db: Database, seeded: None) -> None:
    result = dosing.dose_batch(db, ACTOR, "WB-1")
    # Alkali 520ml of 25L/50.00 = 104c; bleach 260ml of 10L/40.00 = 104c.
    assert result["total_cost_cents"] == 208
    assert result["cost_per_kg_cents"] == pytest.approx(3.2)
    assert consumables.balance(db, "DET-ALK", "NORTH") == 25000 - 520
    forecast = dosing.forecast_usage(db)
    assert {row["consumable_code"]: row["required"] for row in forecast} == {
        "BLEACH": 260,
        "DET-ALK": 520,
    }


def test_dosing_refuses_when_store_short(db: Database, seeded: None) -> None:
    consumables.issue_consumable(db, ACTOR, "BLEACH", 9900, plant_code="NORTH")
    with pytest.raises(ConflictError, match="cannot dose"):
        dosing.dose_batch(db, ACTOR, "WB-1")
    # All-or-nothing: alkali was not issued either.
    assert consumables.balance(db, "DET-ALK", "NORTH") == 25000
