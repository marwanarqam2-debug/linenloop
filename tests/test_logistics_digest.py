"""Logistics digest: findings, readiness score, section shape."""

from __future__ import annotations

import pytest

from linenloop import driver_hours, logistics_digest, territories, vehicle_maintenance
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.plants import add_plant
from linenloop.sites import add_site
from linenloop.vehicles import add_vehicle

ACTOR = "sam"


def test_empty_database_is_fully_ready(db: Database) -> None:
    result = logistics_digest.digest(db, "2027-02-01", "2027-01-01", "2027-01-31")
    assert result["readiness_bps"] == 10000
    assert result["findings"] == []
    assert result["sections"]["maintenance"]["overdue"] == 0
    assert result["sections"]["proof_of_delivery"]["coverage_bps"] == 10000


def test_findings_fold_subsystem_exceptions(db: Database) -> None:
    add_plant(db, ACTOR, "NORTH", "North plant")
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_site(db, ACTOR, "HTL-01", "north", "North Wing")
    add_vehicle(db, ACTOR, "VAN-1", "Sprinter", 1_000_000, 500)
    # Inspection baseline long past: active vehicle overdue (critical).
    vehicle_maintenance.set_schedule(
        db, ACTOR, "VAN-1", "inspection", interval_days=180, last_done_on="2026-01-01"
    )
    # A second schedule with no baseline at all (warning).
    vehicle_maintenance.set_schedule(db, ACTOR, "VAN-1", "service", interval_days=90)
    # Thirteen hours driving in a day breaks the daily limit (critical).
    driver_hours.record_shift(
        db,
        ACTOR,
        "S-1",
        "Jo",
        "2027-01-05T05:00",
        "2027-01-05T19:00",
        break_minutes=45,
        driving_minutes=780,
    )
    result = logistics_digest.digest(db, "2027-02-01", "2027-01-01", "2027-01-31")
    areas = {(row["severity"], row["area"]) for row in result["findings"]}
    assert ("critical", "maintenance") in areas
    assert ("critical", "driver-hours") in areas
    assert ("warning", "maintenance") in areas
    assert ("warning", "territories") in areas  # north site unassigned
    assert result["sections"]["maintenance"]["active_overdue_vehicles"] == ["VAN-1"]
    assert result["sections"]["driver_hours"]["violations"] >= 1
    assert result["sections"]["territories"]["unassigned_sites"] == 1
    expected = 10000 - result["critical_findings"] * 500 - result["warning_findings"] * 100
    assert result["readiness_bps"] == expected
    # Critical findings sort ahead of warnings.
    severities = [row["severity"] for row in result["findings"]]
    assert severities == sorted(severities, key=lambda s: 0 if s == "critical" else 1)


def test_digest_validates_dates(db: Database) -> None:
    with pytest.raises(ValidationError):
        logistics_digest.digest(db, "not-a-date", "2027-01-01", "2027-01-31")
    with pytest.raises(ValidationError):
        logistics_digest.digest(db, "2027-02-01", "2027-01-31", "2027-01-01")
    territories.add_territory(db, ACTOR, "T-1", "North round")
