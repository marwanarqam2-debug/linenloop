"""FIFO vs weighted-average valuation arithmetic."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item, make_plant
from linenloop import consumables, inventory, valuation
from linenloop.db import Database


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    consumables.receive_consumable(
        db,
        ACTOR,
        "DET-ALK",
        10000,
        total_cost_cents=2000,
        plant_code="NORTH",
        received_on="2027-01-01",
    )
    consumables.receive_consumable(
        db,
        ACTOR,
        "DET-ALK",
        10000,
        total_cost_cents=3000,
        plant_code="NORTH",
        received_on="2027-01-10",
    )
    consumables.issue_consumable(db, ACTOR, "DET-ALK", 10000, plant_code="NORTH")


def test_fifo_and_weighted_average_differ_when_prices_rise(db: Database, seeded: None) -> None:
    rows = valuation.consumable_valuation(db, "NORTH", "both")
    assert len(rows) == 1
    row = rows[0]
    assert row["on_hand"] == 10000
    # FIFO: the cheap layer was issued, the 30.00 layer remains.
    assert row["fifo_value_cents"] == 3000
    # Weighted average: 50.00 over 20L = 2.50/10L... 25.00 for 10L.
    assert row["weighted_average_value_cents"] == 2500
    assert row["difference_cents"] == 500
    totals = valuation.valuation_totals(db, "NORTH")
    assert totals["fifo_value_cents"] == 3000
    layers = valuation.layer_detail(db, "DET-ALK")
    assert len(layers) == 1
    assert layers[0]["remaining_value_cents"] == pytest.approx(3000)


def test_linen_valuation_by_pool(db: Database, seeded: None) -> None:
    make_item(db)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 40, plant_code="NORTH")
    rows = {(r["item_code"], r["location"]): r for r in valuation.linen_valuation(db, "NORTH")}
    assert rows[("SHT-Q", "plant")]["replacement_value_cents"] == 60 * 2400
    assert rows[("SHT-Q", "wash")]["pieces"] == 40
    fifo_only = valuation.consumable_valuation(db, "NORTH", "fifo")
    assert "weighted_average_value_cents" not in fifo_only[0]
