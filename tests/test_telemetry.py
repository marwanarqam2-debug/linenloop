"""Meters, readings, allocation reconciliation and batch cost."""

from __future__ import annotations

from datetime import date

import pytest

from conftest import ACTOR, make_item, make_plant
from linenloop import inventory, laundry, telemetry
from linenloop.db import Database
from linenloop.errors import ConflictError


@pytest.fixture()
def metered(db: Database) -> None:
    make_plant(db)
    make_item(db, weight_grams=1000)
    inventory.receive_stock(db, ACTOR, "SHT-Q", 100, plant_code="NORTH")
    inventory.move_stock(db, ACTOR, "SHT-Q", "plant", "wash", 60, plant_code="NORTH")
    for code, pieces in (("B-1", 40), ("B-2", 20)):
        laundry.create_batch(db, ACTOR, code, "standard", 100000, plant_code="NORTH")
        laundry.add_batch_line(db, ACTOR, code, "SHT-Q", pieces)
        for _ in range(4):
            laundry.advance_batch(db, ACTOR, code)
    telemetry.add_meter(db, ACTOR, "ELEC-1", "energy", plant_code="NORTH")
    telemetry.set_utility_rate(db, ACTOR, "energy", 25000, "2026-01-01")
    telemetry.set_utility_rate(db, ACTOR, "water", 300, "2026-01-01")
    today = date.today().isoformat()
    telemetry.record_reading(db, ACTOR, "ELEC-1", f"{today}T00:00", 1000000)
    telemetry.record_reading(db, ACTOR, "ELEC-1", f"{today}T23:00", 1090000)


def test_readings_must_not_go_backwards(db: Database, metered: None) -> None:
    today = date.today().isoformat()
    with pytest.raises(ConflictError, match="backwards"):
        telemetry.record_reading(db, ACTOR, "ELEC-1", f"{today}T23:30", 500)
    usage = telemetry.consumption(db, "ELEC-1", f"{today}T00:00", f"{today}T23:59")
    assert usage["consumption_milli"] == 90000
    assert usage["consumption_units"] == 90.0


def test_allocation_reconciles_to_meter(db: Database, metered: None) -> None:
    today = date.today().isoformat()
    allocated = telemetry.allocate_meter_to_batches(
        db, ACTOR, "ELEC-1", f"{today}T00:00", f"{today}T23:59"
    )
    assert sum(row["quantity_milli"] for row in allocated) == 90000
    by_batch = {row["batch_code"]: row for row in allocated}
    assert by_batch["B-1"]["quantity_milli"] == 60000
    assert by_batch["B-2"]["quantity_milli"] == 30000
    cost = telemetry.batch_cost(db, "B-1")
    assert cost["total_cost_cents"] == 1500
    assert cost["cost_per_kg_cents"] == 37.5
    report = telemetry.intensity_report(db, today, today)
    assert report[0]["quantity_milli"] == 90000


def test_measured_batch_metering(db: Database, metered: None) -> None:
    today = date.today().isoformat()
    cost = telemetry.record_batch_metering(db, ACTOR, "B-1", "water", 500000, today)
    assert cost["metering"][0]["kind"] == "water"


def test_meter_guards(db: Database, metered: None) -> None:
    from linenloop.errors import NotFoundError

    assert telemetry.list_meters(db, plant_code="NORTH", kind="energy")
    assert telemetry.get_meter(db, "ELEC-1")["unit"] == "kWh"
    today = date.today().isoformat()
    with pytest.raises(ConflictError, match="exceeds the later"):
        telemetry.record_reading(db, ACTOR, "ELEC-1", f"{today}T06:00", 2000000)
    with pytest.raises(NotFoundError, match="bracketing"):
        telemetry.consumption(db, "ELEC-1", "2020-01-01T00:00", "2020-01-02T00:00")
    with pytest.raises(NotFoundError, match="no gas utility rate"):
        telemetry.rate_on(db, "gas", today)
    telemetry.set_utility_rate(db, ACTOR, "energy", 30000, "2026-06-01", plant_code="NORTH")
    assert telemetry.rate_on(db, "energy", today, "NORTH") == 30000
    assert telemetry.cost_cents(1000, 25000) == 25
