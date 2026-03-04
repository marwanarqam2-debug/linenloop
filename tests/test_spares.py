"""Spare profiles, VED x ABC matrix, min/max recommendation and costing."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, make_consumable, make_plant
from linenloop import consumables, spares, spares_optimisation, suppliers
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError

TODAY = date.today().isoformat()


def seed_seal(db: Database, *, issued: int = 20, on_hand: int = 30) -> None:
    make_plant(db)
    make_consumable(db, "SEAL-01", "Washer seal", "spare_part")
    consumables.receive_consumable(
        db, ACTOR, "SEAL-01", issued + on_hand, total_cost_cents=50000, plant_code="NORTH"
    )
    if issued:
        consumables.issue_consumable(db, ACTOR, "SEAL-01", issued, plant_code="NORTH")


def profile_seal(db: Database) -> None:
    spares.set_profile(
        db,
        ACTOR,
        "SEAL-01",
        "V",
        lead_time_days=9,
        unit_cost_cents=1000,
        holding_rate_bps=2000,
        stockout_cost_cents=5000,
        service_level_percent=95,
        review_days=30,
    )


def test_profile_defaults_from_matrix(db: Database) -> None:
    seed_seal(db)
    profile = spares.set_profile(db, ACTOR, "SEAL-01", "V", unit_cost_cents=1000)
    # Sole spare with usage value classes A; AV policy is 99% / 7 days.
    assert profile["service_level_percent"] == 99
    assert profile["review_days"] == 7
    assert profile["criticality"] == "V"


def test_profile_upsert_keeps_band(db: Database) -> None:
    seed_seal(db)
    profile_seal(db)
    spares_optimisation.apply_min_max(db, ACTOR, "SEAL-01", TODAY, window_days=10)
    updated = spares.set_profile(
        db,
        ACTOR,
        "SEAL-01",
        "E",
        lead_time_days=5,
        unit_cost_cents=1100,
        service_level_percent=95,
        review_days=30,
    )
    assert updated["criticality"] == "E"
    assert updated["min_quantity"] == 48
    assert len(spares.list_profiles(db)) == 1
    assert len(spares.list_profiles(db, "E")) == 1
    assert spares.list_profiles(db, "V") == []


def test_recommend_min_max_exact(db: Database) -> None:
    seed_seal(db)  # issued 20 today; 10-day window: mean 2, stddev 6
    profile_seal(db)
    rec = spares_optimisation.recommend_min_max(db, "SEAL-01", TODAY, window_days=10)
    assert rec["daily_mean_milli"] == 2000
    assert rec["daily_stddev_milli"] == 6000
    assert rec["lead_time_demand"] == 18
    assert rec["safety_stock"] == 30  # ceil(1.645 * 6 * 3)
    assert rec["recommended_min"] == 48
    assert rec["recommended_max"] == 108  # + 30 review days at 2/day
    assert rec["on_hand"] == 30
    assert rec["below_recommended_min"] is True


def test_apply_min_max_writes_consumable_levels(db: Database) -> None:
    seed_seal(db)
    profile_seal(db)
    applied = spares_optimisation.apply_min_max(db, ACTOR, "SEAL-01", TODAY, window_days=10)
    assert applied["min_quantity"] == 48
    assert applied["max_quantity"] == 108
    consumable = consumables.get_consumable(db, "SEAL-01")
    assert consumable["reorder_level"] == 48
    assert consumable["safety_stock"] == 30


def test_criticality_matrix_cells(db: Database) -> None:
    seed_seal(db, issued=20)
    consumables.add_consumable(db, ACTOR, "BELT-01", "Drive belt", "spare_part", unit="piece")
    consumables.receive_consumable(db, ACTOR, "BELT-01", 5, plant_code="NORTH")
    consumables.issue_consumable(db, ACTOR, "BELT-01", 1, plant_code="NORTH")
    profile_seal(db)
    spares.set_profile(db, ACTOR, "BELT-01", "D", unit_cost_cents=100)
    rows = {
        row["consumable_code"]: row for row in spares_optimisation.criticality_matrix(db, TODAY)
    }
    assert rows["SEAL-01"]["cell"] == "AV"
    assert rows["SEAL-01"]["annual_value_cents"] == 20000
    assert rows["BELT-01"]["criticality"] == "D"
    assert rows["BELT-01"]["abc_class"] in ("B", "C")


def test_optimisation_report_prices_both_bands(db: Database) -> None:
    seed_seal(db)
    profile_seal(db)
    (row,) = spares_optimisation.optimisation_report(db, TODAY, window_days=10)
    assert row["current_min"] == 0
    assert row["recommended_min"] == 48
    assert row["recommended_max"] == 108
    # Recommended holding: average 78 * 1000c * 20% = 15600c/year.
    assert row["recommended_holding_cents_per_year"] == 15600
    assert row["current_stockout_cents_per_year"] > row["recommended_stockout_cents_per_year"]
    assert row["saving_cents_per_year"] == (
        row["current_total_cents_per_year"] - row["recommended_total_cents_per_year"]
    )
    assert row["saving_cents_per_year"] > 0


def test_optimisation_after_apply_saving_vanishes(db: Database) -> None:
    seed_seal(db)
    profile_seal(db)
    spares_optimisation.apply_min_max(db, ACTOR, "SEAL-01", TODAY, window_days=10)
    (row,) = spares_optimisation.optimisation_report(db, TODAY, window_days=10)
    assert row["saving_cents_per_year"] == 0


def test_unprofiled_and_missing_profile(db: Database) -> None:
    seed_seal(db)
    assert [row["consumable_code"] for row in spares_optimisation.unprofiled_spares(db)] == [
        "SEAL-01"
    ]
    with pytest.raises(NotFoundError):
        spares.get_profile(db, "SEAL-01")
    profile_seal(db)
    assert spares_optimisation.unprofiled_spares(db) == []


def test_suggest_profile_cost(db: Database) -> None:
    seed_seal(db)
    suppliers.add_supplier(db, ACTOR, "PARTCO", "Parts Co", lead_time_days=9)
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "PARTCO",
        "SEAL-10",
        "Seal ten-pack",
        9500,
        consumable_code="SEAL-01",
        pack_quantity=10,
    )
    suggestion = spares_optimisation.suggest_profile_cost(db, "SEAL-01")
    assert suggestion["unit_cost_cents"] == 950
    assert suggestion["lead_time_days"] == 9
    consumables.add_consumable(db, ACTOR, "BELT-01", "Belt", "spare_part", unit="piece")
    with pytest.raises(ConflictError):
        spares_optimisation.suggest_profile_cost(db, "BELT-01")
