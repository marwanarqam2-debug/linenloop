"""Intensity, carbon, end-of-life, wearers and room par."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, make_contract, make_item, make_plant, seed_customer_item
from linenloop import end_of_life, inventory, laundry, room_par, sustainability, telemetry, uniforms
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.pieces import register_piece_range
from linenloop.sites import add_site


@pytest.fixture()
def washed(db: Database) -> str:
    make_plant(db)
    make_item(db, weight_grams=1000)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 40, plant_code="NORTH")
    laundry.create_batch(db, ACTOR, "B-1", "standard", 100000, plant_code="NORTH")
    laundry.add_batch_line(db, ACTOR, "B-1", "SHT-Q", 40)
    for _ in range(4):
        laundry.advance_batch(db, ACTOR, "B-1")
    telemetry.set_utility_rate(db, ACTOR, "water", 300, "2026-01-01")
    telemetry.set_utility_rate(db, ACTOR, "energy", 25000, "2026-01-01")
    today = date.today().isoformat()
    # 400 litres and 20 kWh for a 40 kg load.
    telemetry.record_batch_metering(db, ACTOR, "B-1", "water", 400000, today)
    telemetry.record_batch_metering(db, ACTOR, "B-1", "energy", 20000, today)
    return today


def test_intensity_and_carbon(db: Database, washed: str) -> None:
    rows = sustainability.intensity(db, washed, washed)
    assert len(rows) == 1
    group = rows[0]
    assert group["plant_code"] == "NORTH" and group["load_grams"] == 40000
    assert group["kinds"]["water"]["milli_per_kg"] == 10000  # 10 L/kg
    assert group["kinds"]["energy"]["milli_per_kg"] == 500  # 0.5 kWh/kg
    assert group["unfactored_kinds"] == ["energy", "water"]
    sustainability.set_emission_factor(
        db, ACTOR, "energy", 400, "2026-01-01", "operator grid factor 2026"
    )
    sustainability.set_emission_factor(db, ACTOR, "water", 1, "2026-01-01", "operator water factor")
    with pytest.raises(ConflictError, match="already applies"):
        sustainability.set_emission_factor(db, ACTOR, "energy", 1, "2026-01-01", "x")
    rows = sustainability.intensity(db, washed, washed)
    # 20 kWh x 400 g + 400 L x 1 g = 8400 g over 40 kg = 210 g/kg.
    assert rows[0]["kinds"]["carbon"]["milli_per_kg"] == 210000
    assert rows[0]["unfactored_kinds"] == []


def test_targets(db: Database, washed: str) -> None:
    sustainability.set_target(
        db, ACTOR, "T-WATER", "water_per_kg", 9000, washed, washed, plant_code="NORTH"
    )
    progress = sustainability.target_progress(db, "T-WATER")
    assert progress["actual_milli_per_kg"] == 10000
    assert progress["met"] is False
    assert progress["variance_milli"] == 1000
    sustainability.set_target(db, ACTOR, "T-ENERGY", "energy_per_kg", 600, washed, washed)
    assert sustainability.target_progress(db, "T-ENERGY")["met"] is True
    assert len(sustainability.list_targets(db)) == 2


def test_disposal_routes_and_mass_balance(db: Database) -> None:
    seed_customer_item(db, stock=100, weight_grams=500)
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "retired", 10)
    disposal = end_of_life.record_disposal(
        db,
        ACTOR,
        "DISP-1",
        "SHT-Q",
        6,
        "recycle",
        "2027-02-01",
        reason="worn",
        destination="Textile recycler",
    )
    assert disposal["weight_grams"] == 3000
    end_of_life.record_disposal(db, ACTOR, "DISP-2", "SHT-Q", 4, "landfill", "2027-02-02")
    with pytest.raises(ConflictError, match="retired pool holds 0"):
        end_of_life.record_disposal(db, ACTOR, "DISP-3", "SHT-Q", 1, "rag", "2027-02-03")
    summary = end_of_life.disposal_summary(db, "2027-02-01", "2027-02-28")
    assert summary["total_pieces"] == 10
    assert summary["diversion_bps"] == 6000
    balance = end_of_life.mass_balance(db, "SHT-Q")[0]
    assert balance["in_pieces"] == 100
    assert balance["disposed_pieces"] == 10
    assert balance["remaining_pieces"] == 90
    assert balance["variance_pieces"] == 0


def test_tagged_piece_disposal(db: Database) -> None:
    seed_customer_item(db, weight_grams=500)
    make_plant(db)
    register_piece_range(db, ACTOR, "SHT-Q", "SHT", 1, 2, plant_code="NORTH")
    disposal = end_of_life.record_disposal(
        db,
        ACTOR,
        "DISP-P",
        "SHT-Q",
        1,
        "reuse",
        "2027-02-01",
        piece_tag="SHT-000001",
    )
    assert disposal["piece_tag"] == "SHT-000001"
    piece = db.query_one("SELECT status FROM pieces WHERE tag = 'SHT-000001'")
    assert piece is not None and piece["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        end_of_life.record_disposal(
            db, ACTOR, "DISP-Q", "SHT-Q", 1, "reuse", "2027-02-02", piece_tag="SHT-000001"
        )
    with pytest.raises(ValidationError, match="exactly one"):
        end_of_life.record_disposal(
            db, ACTOR, "DISP-R", "SHT-Q", 2, "reuse", "2027-02-02", piece_tag="SHT-000002"
        )


def test_wearers_fitting_and_exchange(db: Database) -> None:
    seed_customer_item(db)
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    uniforms.add_wearer(
        db, ACTOR, "W-1", "HTL-01", "Ana", site_code="north", department="housekeeping"
    )
    uniforms.set_fitting(db, ACTOR, "W-1", "SHT-Q", "M", sets_issued=3, measured_on="2027-01-10")
    exchange = uniforms.exchange_size(
        db, ACTOR, "EX-1", "W-1", "SHT-Q", "L", "2027-02-01", quantity=2, reason="fit"
    )
    assert exchange["from_size"] == "M" and exchange["to_size"] == "L"
    wearer = uniforms.get_wearer(db, "W-1")
    assert wearer["profile"][0]["size_label"] == "L"
    assert uniforms.exchange_history(db, "W-1")[0]["code"] == "EX-1"
    demand = uniforms.size_demand(db, "HTL-01")
    assert demand[0]["sets"] == 3 and demand[0]["size_label"] == "L"
    with pytest.raises(ConflictError, match="already wears"):
        uniforms.exchange_size(db, ACTOR, "EX-2", "W-1", "SHT-Q", "L", "2027-02-02")
    uniforms.set_wearer_status(db, ACTOR, "W-1", "left")
    with pytest.raises(StateError, match="frozen"):
        uniforms.set_fitting(db, ACTOR, "W-1", "SHT-Q", "XL")
    assert uniforms.size_demand(db, "HTL-01") == []


def test_room_par_model(db: Database) -> None:
    seed_customer_item(db)
    make_contract(db, par_level=100)
    room_par.add_room_type(
        db, ACTOR, "RT-STD", "HTL-01", "Standard", 50, occupancy_bps=8000, par_sets_milli=3000
    )
    room_par.set_room_line(db, ACTOR, "RT-STD", "SHT-Q", 2000)  # 2 per room
    model = room_par.par_model(db, "HTL-01")
    item = model["items"][0]
    # 50 rooms x 80% x 2 pieces x 3 sets = 240 required, contract 100.
    assert item["required_par"] == 240
    assert item["contract_par"] == 100
    assert item["under_par"] is True
    assert model["under_par_items"] == ["SHT-Q"]
    scenario = room_par.occupancy_scenario(db, "HTL-01", 5000)
    assert scenario["required_par"]["SHT-Q"] == 150
    room_par.retire_room_type(db, ACTOR, "RT-STD")
    assert room_par.par_model(db, "HTL-01")["under_par_items"] == []
