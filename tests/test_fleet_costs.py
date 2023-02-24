"""Fleet running costs: fuel plus maintenance over a shared span."""

from __future__ import annotations

import pytest

from linenloop import fleet_costs, fuel, vehicle_maintenance
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.vehicles import add_vehicle

ACTOR = "sam"


def _seed(db: Database) -> None:
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", 1_000_000, 500)
    add_vehicle(db, ACTOR, "VAN-2", "Transit", 1_000_000, 500)
    add_vehicle(db, ACTOR, "VAN-3", "Forgotten", 1_000_000, 500)
    # VAN-1: 1000 km span, 120.00 fuel + 80.00 maintenance.
    fuel.record_purchase(
        db, ACTOR, "F-1", "VAN-1", "2027-01-03", 50_000, 6000, 10_000, full_tank=True
    )
    fuel.record_purchase(
        db, ACTOR, "F-2", "VAN-1", "2027-01-20", 50_000, 6000, 11_000, full_tank=True
    )
    vehicle_maintenance.record_event(
        db,
        ACTOR,
        "M-1",
        "VAN-1",
        "service",
        "2027-01-25",
        11_000,
        cost_cents=8000,
        downtime_hours=4,
    )
    # VAN-2: spend but a single reading, so no measurable span.
    fuel.record_purchase(db, ACTOR, "F-3", "VAN-2", "2027-01-10", 40_000, 5000, 20_000)


def test_fleet_cost_report(db: Database) -> None:
    _seed(db)
    report = fleet_costs.fleet_cost_report(db, "2027-01-01", "2027-01-31")
    by_code = {row["vehicle_code"]: row for row in report["vehicles"]}
    van1 = by_code["VAN-1"]
    assert van1["distance_km"] == 1000
    assert van1["total_cents"] == 20000
    assert van1["total_milli_cents_per_km"] == 20000
    assert van1["fuel_milli_cents_per_km"] == 12000
    assert van1["maintenance_milli_cents_per_km"] == 8000
    assert van1["downtime_hours"] == 4
    van2 = by_code["VAN-2"]
    assert van2["total_cents"] == 5000
    assert van2["total_milli_cents_per_km"] is None
    assert report["idle_vehicles"] == ["VAN-3"]
    assert report["most_expensive_vehicle"] == "VAN-1"
    assert report["total_cents"] == 25000
    assert report["distance_km"] == 1000
    assert report["fleet_milli_cents_per_km"] == 25000


def test_fleet_cost_report_empty_period(db: Database) -> None:
    _seed(db)
    report = fleet_costs.fleet_cost_report(db, "2027-03-01", "2027-03-31")
    assert report["total_cents"] == 0
    assert report["fleet_milli_cents_per_km"] is None
    assert report["most_expensive_vehicle"] is None
    assert report["idle_vehicles"] == ["VAN-1", "VAN-2", "VAN-3"]
    with pytest.raises(ValidationError):
        fleet_costs.fleet_cost_report(db, "2027-03-31", "2027-03-01")
