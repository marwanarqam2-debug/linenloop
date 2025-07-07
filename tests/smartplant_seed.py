"""Shared seeding for the smart-plant tests, in one place.

Everything seeds through the real domain paths, so the figures are
the ones production code produces:

* TEMP-1 hourly 60/62/64/66 degC: sum 252000, mean/median 63000,
  population stddev 2236 milli-degC (variance 5,000,000 exactly);
* VIB-1 daily 4000..6000 milli-mm/s rising 500/day: against an 8000
  threshold the trend crosses in exactly 96 hours (2027-03-09);
* RUN-1 at 1010 run-hours, last serviced at 600, interval 500:
  exactly 90 run-hours remain, 3990 hours of rated life;
* twin SORT 2000 / WASH 1200 / DRY 1000 / IRON 800 / PACK 1500
  pieces per hour: at demand 900 the bottleneck is IRON, shortfall
  100, utilisation 11250 bps; one more ironer moves the bottleneck
  to DRY at 1000 and clears the shortfall.
"""

from __future__ import annotations

from conftest import make_machine, make_plant
from linenloop import smartplant_ingest, smartplant_sensors, smartplant_twin
from linenloop.db import Database

ACTOR = "sam"
REVIEWER = "rue"


def plant_and_machines(db: Database) -> None:
    make_plant(db)
    make_machine(db)  # W-1 washer at NORTH
    make_machine(db, code="D-1", name="Dryer 1", kind="dryer")


def sensors(db: Database) -> None:
    plant_and_machines(db)
    smartplant_sensors.add_sensor(
        db,
        ACTOR,
        "TEMP-1",
        "NORTH",
        "Washer bath temperature",
        "temperature_c",
        0,
        120_000,
        machine_code="W-1",
        location="wash hall",
        sample_interval_seconds=3600,
        calibration_due_on="2027-06-01",
        installed_on="2027-01-15",
    )
    smartplant_sensors.add_sensor(
        db,
        ACTOR,
        "VIB-1",
        "NORTH",
        "Dryer bearing vibration",
        "vibration_mm_s",
        0,
        20_000,
        machine_code="D-1",
        sample_interval_seconds=86_400,
        calibration_due_on="2027-06-01",
    )
    smartplant_sensors.add_sensor(
        db,
        ACTOR,
        "RUN-1",
        "NORTH",
        "Dryer run hours",
        "run_hours",
        0,
        100_000_000,
        machine_code="D-1",
        sample_interval_seconds=86_400,
        calibration_due_on="2027-06-01",
    )


def temp_series(db: Database) -> None:
    for hour, value in enumerate((60_000, 62_000, 64_000, 66_000)):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", f"2027-03-01T0{hour}:00:00", value)


def vib_series(db: Database) -> None:
    for day, value in enumerate((4_000, 4_500, 5_000, 5_500, 6_000), start=1):
        smartplant_ingest.add_reading(db, ACTOR, "VIB-1", f"2027-03-0{day}T00:00:00", value)


def run_hours_series(db: Database) -> None:
    smartplant_ingest.add_reading(db, ACTOR, "RUN-1", "2027-03-01T00:00:00", 1_000_000)
    smartplant_ingest.add_reading(db, ACTOR, "RUN-1", "2027-03-02T00:00:00", 1_010_000)


def seeded(db: Database) -> None:
    sensors(db)
    temp_series(db)
    vib_series(db)
    run_hours_series(db)


def twin(db: Database) -> None:
    if not db.query_one("SELECT id FROM plants WHERE code = 'NORTH'"):
        make_plant(db)
    nodes = (
        ("SORT", "Sort", "sort", 1, 1000, 2),
        ("WASH", "Wash", "wash", 2, 600, 2),
        ("DRY", "Dry", "dry", 3, 500, 2),
        ("IRON", "Iron", "iron", 4, 400, 2),
        ("PACK", "Pack", "pack", 5, 1500, 1),
    )
    for code, name, stage, sequence, rate, machines in nodes:
        smartplant_twin.add_node(
            db,
            ACTOR,
            code,
            "NORTH",
            name,
            stage,
            sequence,
            rate,
            machines_count=machines,
            buffer_pieces=500,
        )
    for source, target, minutes in (
        ("SORT", "WASH", 10),
        ("WASH", "DRY", 5),
        ("DRY", "IRON", 15),
        ("IRON", "PACK", 5),
    ):
        smartplant_twin.add_link(db, ACTOR, source, target, transfer_minutes=minutes)
