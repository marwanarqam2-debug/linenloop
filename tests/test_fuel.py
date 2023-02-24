"""Fuel purchases, full-tank consumption, anomalies and summaries."""

from __future__ import annotations

import pytest

from linenloop import fuel
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.vehicles import add_vehicle, set_vehicle_status

ACTOR = "sam"


@pytest.fixture()
def seeded(db: Database) -> None:
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", capacity_grams=800000, capacity_pieces=2000)
    add_vehicle(db, ACTOR, "VAN-2", "Transit", capacity_grams=600000, capacity_pieces=1500)


def fill(
    db: Database,
    code: str,
    on: str,
    litres_milli: int,
    cost: int,
    odo: int,
    full: bool = False,
    vehicle: str = "VAN-1",
) -> None:
    fuel.record_purchase(db, ACTOR, code, vehicle, on, litres_milli, cost, odo, full_tank=full)


def test_purchase_guards(db: Database, seeded: None) -> None:
    row = fuel.record_purchase(
        db, ACTOR, "F-1", "VAN-1", "2027-01-05", 40000, 6000, 50000, station="Depot", full_tank=True
    )
    assert row["vehicle_code"] == "VAN-1"
    assert row["full_tank"] == 1
    with pytest.raises(ConflictError):
        fill(db, "F-1", "2027-01-06", 10000, 1500, 50100)
    with pytest.raises(ValidationError):  # odometer backwards
        fill(db, "F-2", "2027-01-06", 10000, 1500, 49999)
    with pytest.raises(ValidationError):  # backdated
        fill(db, "F-2", "2027-01-04", 10000, 1500, 50100)
    with pytest.raises(ValidationError):
        fill(db, "F-2", "2027-01-06", 0, 1500, 50100)
    set_vehicle_status(db, ACTOR, "VAN-2", "retired")
    with pytest.raises(StateError):
        fill(db, "F-9", "2027-01-06", 10000, 1500, 1000, vehicle="VAN-2")
    assert [p["code"] for p in fuel.list_purchases(db, "VAN-1")] == ["F-1"]


def test_consumption_segments_full_tank_to_full_tank(db: Database, seeded: None) -> None:
    fill(db, "F-1", "2027-01-01", 50000, 7500, 50000, full=True)
    fill(db, "F-2", "2027-01-08", 20000, 3000, 50250)  # partial
    fill(db, "F-3", "2027-01-15", 20000, 3200, 50500, full=True)
    fill(db, "F-4", "2027-01-22", 45000, 7200, 51000, full=True)
    segments = fuel.consumption_segments(db, "VAN-1")
    assert len(segments) == 2
    first, second = segments
    # Opening fill excluded; partial + closing counted: 40L / 500km.
    assert first["from_code"] == "F-1"
    assert first["to_code"] == "F-3"
    assert first["distance_km"] == 500
    assert first["litres_milli"] == 40000
    assert first["cost_cents"] == 6200
    assert first["fills"] == 2
    assert first["litres_per_100km_milli"] == 8000
    assert first["cost_milli_cents_per_km"] == 12400
    assert second["litres_per_100km_milli"] == 9000
    summary = fuel.consumption_summary(db, "VAN-1")
    assert summary["segments"] == 2
    assert summary["distance_km"] == 1000
    assert summary["litres_milli"] == 85000
    assert summary["litres_per_100km_milli"] == 8500
    assert summary["cost_milli_cents_per_km"] == 13400
    assert summary["purchases"] == 4
    assert summary["full_tanks"] == 3


def test_consumption_needs_two_full_tanks(db: Database, seeded: None) -> None:
    fill(db, "F-1", "2027-01-01", 20000, 3000, 50000)
    fill(db, "F-2", "2027-01-08", 20000, 3000, 50500, full=True)
    assert fuel.consumption_segments(db, "VAN-1") == []
    summary = fuel.consumption_summary(db, "VAN-1")
    assert summary["litres_per_100km_milli"] is None
    assert summary["cost_milli_cents_per_km"] is None


def seed_segments(db: Database, rates_litres: list[int]) -> None:
    """Full tanks every 500 km burning the given litres per segment."""
    fill(db, "F-0", "2027-01-01", 50000, 7500, 50000, full=True)
    for index, litres in enumerate(rates_litres, start=1):
        fill(
            db,
            f"F-{index}",
            f"2027-01-{1 + index * 3:02d}",
            litres * 1000,
            litres * 150,
            50000 + index * 500,
            full=True,
        )


def test_anomalies_against_rolling_median(db: Database, seeded: None) -> None:
    # Segments: 8, 8, 9, 8 then 12 litres/100km. Median of priors
    # before the last is 8000 milli; 12000 is +5000 bps over it.
    seed_segments(db, [40, 40, 45, 40, 60])
    flagged = fuel.anomalies(db, "VAN-1")
    assert len(flagged) == 1
    assert flagged[0]["to_code"] == "F-5"
    assert flagged[0]["litres_per_100km_milli"] == 12000
    assert flagged[0]["median_litres_per_100km_milli"] == 8000
    assert flagged[0]["excess_bps"] == 5000
    assert flagged[0]["prior_segments"] == 4
    # A threshold above the excess clears it; too little history too.
    assert fuel.anomalies(db, "VAN-1", threshold_bps=6000) == []
    assert fuel.anomalies(db, "VAN-1", min_prior_segments=5) == []
    assert fuel.anomalies(db) == flagged


def test_anomalies_none_for_steady_van(db: Database, seeded: None) -> None:
    seed_segments(db, [40, 41, 40, 42, 41])
    assert fuel.anomalies(db, "VAN-1") == []


def test_monthly_summary(db: Database, seeded: None) -> None:
    fill(db, "F-1", "2027-01-05", 40000, 6000, 50000, full=True)
    fill(db, "F-2", "2027-01-20", 20000, 3200, 50500)
    fill(db, "F-3", "2027-02-03", 30000, 4800, 51000, full=True)
    fill(db, "F-4", "2027-01-10", 10000, 1600, 30000, vehicle="VAN-2")
    rows = fuel.monthly_summary(db, "2027-01-01", "2027-02-28")
    assert [(r["month"], r["vehicle_code"]) for r in rows] == [
        ("2027-01", "VAN-1"),
        ("2027-01", "VAN-2"),
        ("2027-02", "VAN-1"),
    ]
    january = rows[0]
    assert january["purchases"] == 2
    assert january["litres_milli"] == 60000
    assert january["cost_cents"] == 9200
    assert january["full_tanks"] == 1
    # 9200 cents / 60 litres = 153.333 cents/litre.
    assert january["price_milli_cents_per_litre"] == 153333
    assert len(fuel.monthly_summary(db, "2027-01-01", "2027-02-28", "VAN-2")) == 1
