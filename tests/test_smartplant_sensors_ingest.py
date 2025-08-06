"""Smart-plant sensor registry, calibration and telemetry ingestion."""

from __future__ import annotations

import json
import pathlib

import pytest

from linenloop import smartplant_calibrations, smartplant_ingest, smartplant_sensors
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from smartplant_seed import ACTOR, seeded, sensors, temp_series


def test_sensor_registration_and_boundaries(db: Database) -> None:
    sensors(db)
    row = smartplant_sensors.get_sensor(db, "TEMP-1")
    assert row["unit"] == "deg_c" and row["plant_code"] == "NORTH"
    assert row["machine_code"] == "W-1" and row["status"] == "active"
    with pytest.raises(ConflictError, match="already exists"):
        smartplant_sensors.add_sensor(db, ACTOR, "TEMP-1", "NORTH", "dup", "temperature_c", 0, 1000)
    with pytest.raises(ValidationError, match="physical range"):
        smartplant_sensors.add_sensor(
            db, ACTOR, "HUM-1", "NORTH", "hum", "humidity_pct", 0, 100_001
        )
    with pytest.raises(ValidationError, match="empty"):
        smartplant_sensors.add_sensor(
            db, ACTOR, "HUM-1", "NORTH", "hum", "humidity_pct", 50_000, 50_000
        )
    with pytest.raises(ValidationError, match="must be a whole number of milli-units"):
        smartplant_sensors.add_sensor(
            db, ACTOR, "HUM-1", "NORTH", "hum", "humidity_pct", 0, 99_000.0
        )  # type: ignore[arg-type]
    # A sensor on a machine in another plant is a registry error.
    from conftest import make_machine, make_plant

    make_plant(db, code="SOUTH", name="South plant")
    make_machine(db, code="W-9", plant_code="SOUTH")
    with pytest.raises(ValidationError, match="not NORTH"):
        smartplant_sensors.add_sensor(
            db, ACTOR, "TEMP-9", "NORTH", "x", "temperature_c", 0, 1000, machine_code="W-9"
        )


def test_sensor_status_transitions_and_retire_guard(db: Database) -> None:
    seeded(db)
    from linenloop import smartplant_alerts

    smartplant_alerts.add_rule(db, ACTOR, "TEMP-HI", "TEMP-1", "bath hot", "above", 90_000)
    with pytest.raises(StateError, match="still feeds 1"):
        smartplant_sensors.set_sensor_status(db, ACTOR, "TEMP-1", "retired")
    smartplant_alerts.set_rule_status(db, ACTOR, "TEMP-HI", "disabled")
    row = smartplant_sensors.set_sensor_status(db, ACTOR, "TEMP-1", "retired")
    assert row["status"] == "retired"
    with pytest.raises(StateError, match="cannot move"):
        smartplant_sensors.set_sensor_status(db, ACTOR, "TEMP-1", "active")
    with pytest.raises(StateError, match="retired"):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-02T00:00:00", 60_000)


def test_calibration_shifts_offset_exactly(db: Database) -> None:
    sensors(db)
    # Reference 60.000 degC, sensor raw reads 61.500: drift +1500.
    result = smartplant_calibrations.record_calibration(
        db, ACTOR, "TEMP-1", "2027-03-01", 60_000, 61_500, 2_000, interval_days=180
    )
    assert result["drift_milli"] == 1_500 and result["result"] == "pass"
    assert result["offset_before_milli"] == 0 and result["offset_after_milli"] == -1_500
    assert result["calibration_due_on"] == "2027-08-28"
    sensor = smartplant_sensors.get_sensor(db, "TEMP-1")
    assert sensor["calibration_offset_milli"] == -1_500
    assert sensor["calibrated_on"] == "2027-03-01" and sensor["status"] == "active"
    # New readings land corrected: raw 61500 now reads exactly 60000.
    reading = smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T01:00:00", 61_500)
    assert reading["value_milli"] == 60_000 and reading["raw_value_milli"] == 61_500


def test_failed_calibration_degrades_then_recovers(db: Database) -> None:
    sensors(db)
    result = smartplant_calibrations.record_calibration(
        db, ACTOR, "VIB-1", "2027-03-01", 5_000, 9_000, 1_000
    )
    assert result["drift_milli"] == 4_000 and result["result"] == "fail"
    assert smartplant_sensors.get_sensor(db, "VIB-1")["status"] == "degraded"
    # Offset moved by -4000, so raw 9000 now corrects to the 5000 reference.
    result = smartplant_calibrations.record_calibration(
        db, ACTOR, "VIB-1", "2027-03-02", 5_000, 9_000, 1_000
    )
    assert result["drift_milli"] == 0 and result["result"] == "pass"
    assert smartplant_sensors.get_sensor(db, "VIB-1")["status"] == "active"
    history = smartplant_calibrations.list_calibrations(db, "VIB-1")
    assert [row["result"] for row in history] == ["fail", "pass"]


def test_calibration_gain_applies_before_offset(db: Database) -> None:
    sensors(db)
    smartplant_sensors.add_sensor(
        db,
        ACTOR,
        "CUR-1",
        "NORTH",
        "Washer current",
        "current_a",
        0,
        500_000,
        machine_code="W-1",
        calibration_gain_bps=10_500,
        calibration_offset_milli=100,
    )
    reading = smartplant_ingest.add_reading(db, ACTOR, "CUR-1", "2027-03-01T00:00:00", 100_000)
    # round(100000 * 10500 / 10000) + 100 = 105100 exactly.
    assert reading["value_milli"] == 105_100


def test_calibration_due_report(db: Database) -> None:
    sensors(db)
    smartplant_sensors.add_sensor(db, ACTOR, "PH-1", "NORTH", "Effluent pH", "ph", 0, 14_000)
    report = smartplant_calibrations.calibration_due(db, "2027-06-01")
    assert report["due_count"] == 3 and report["has_overdue"] is True
    due = report["due"]
    assert isinstance(due, list) and due[0]["days_overdue"] == 0
    assert report["unknown_count"] == 1
    early = smartplant_calibrations.calibration_due(db, "2027-05-01")
    assert early["due_count"] == 0 and early["has_overdue"] is False


def _write(tmp_path: pathlib.Path, name: str, text: str) -> str:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_csv_import_partial_with_typed_failures(db: Database, tmp_path: pathlib.Path) -> None:
    sensors(db)
    path = _write(
        tmp_path,
        "gateway.csv",
        "\n".join(
            [
                "sensor_code,observed_at,value_milli,quality",
                "TEMP-1,2027-03-01T00:00:00,60000,good",
                "TEMP-1,2027-03-01T01:00:00,62000,good",
                "TEMP-1,2027-03-01T01:00:00,62000,good",  # exact duplicate
                "TEMP-1,2027-03-01T01:00:00,63000,good",  # conflicting duplicate
                "NOPE-1,2027-03-01T00:00:00,1000,good",  # unknown sensor
                "TEMP-1,2027-03-01 02:00,64000,good",  # bad timestamp
                "TEMP-1,2027-03-01T02:00:00,64.5,good",  # decimal, not milli
                "TEMP-1,2027-03-01T03:00:00,999999,good",  # out of plausible range
                "TEMP-1,2027-03-01T04:00:00,66000,weird",  # bad quality
                "TEMP-1,2027-03-01T05:00:00,,good",  # missing value
                "TEMP-1,2027-02-28T23:00:00,58000,suspect",  # late, suspect, accepted
                "",
            ]
        ),
    )
    result = smartplant_ingest.import_file(db, ACTOR, "IMP-1", path)
    assert result["status"] == "partial" and result["has_failures"] is True
    assert result["rows_total"] == 11 and result["rows_imported"] == 3
    assert result["rows_duplicate"] == 1 and result["rows_failed"] == 7
    assert result["rows_out_of_order"] == 1
    failures = smartplant_ingest.list_import_failures(db, "IMP-1")
    assert [(row["row_number"], row["error_code"]) for row in failures] == [
        (5, "duplicate_conflict"),
        (6, "unknown_sensor"),
        (7, "bad_timestamp"),
        (8, "bad_value"),
        (9, "out_of_range"),
        (10, "bad_quality"),
        (11, "missing_field"),
    ]
    readings = smartplant_ingest.list_readings(db, "TEMP-1")
    assert [(row["observed_at"], row["value_milli"], row["late"]) for row in readings] == [
        ("2027-02-28T23:00:00", 58_000, 1),
        ("2027-03-01T00:00:00", 60_000, 0),
        ("2027-03-01T01:00:00", 62_000, 0),
    ]
    # Re-importing the same file imports nothing new.
    again = smartplant_ingest.import_file(db, ACTOR, "IMP-2", path)
    assert again["rows_imported"] == 0 and again["rows_duplicate"] == 4
    assert again["rows_failed"] == 7 and again["status"] == "partial"


def test_json_import_and_float_refusal(db: Database, tmp_path: pathlib.Path) -> None:
    sensors(db)
    payload = {
        "readings": [
            {"sensor_code": "VIB-1", "observed_at": "2027-03-01T00:00:00", "value_milli": 4000},
            {"sensor": "VIB-1", "observed_at": "2027-03-02T00:00:00", "value_milli": 4.5},
            {"sensor_code": "VIB-1", "observed_at": "2027-03-03T00:00:00", "value_milli": True},
            {
                "sensor_code": "VIB-1",
                "observed_at": "2027-03-04T00:00:00",
                "value_milli": 5500,
                "extra": 1,
            },
            "not-an-object",
        ]
    }
    path = _write(tmp_path, "gateway.json", json.dumps(payload))
    result = smartplant_ingest.import_file(db, ACTOR, "IMP-J", path)
    assert result["rows_total"] == 5 and result["rows_imported"] == 1
    assert result["rows_failed"] == 4 and result["format"] == "json"
    codes = [row["error_code"] for row in smartplant_ingest.list_import_failures(db, "IMP-J")]
    assert codes == ["bad_value", "bad_value", "bad_row", "bad_row"]


def test_import_file_level_refusals(db: Database, tmp_path: pathlib.Path) -> None:
    sensors(db)
    bad_header = _write(tmp_path, "bad.csv", "sensor,value\nTEMP-1,1\n")
    with pytest.raises(ValidationError, match="header must include"):
        smartplant_ingest.import_file(db, ACTOR, "IMP-B", bad_header)
    empty = _write(tmp_path, "empty.csv", "sensor_code,observed_at,value_milli\n")
    with pytest.raises(ValidationError, match="no data rows"):
        smartplant_ingest.import_file(db, ACTOR, "IMP-E", empty)
    with pytest.raises(Exception, match="cannot read telemetry file"):
        smartplant_ingest.import_file(db, ACTOR, "IMP-X", str(tmp_path / "missing.csv"))
    weird = _write(tmp_path, "data.xml", "<x/>")
    with pytest.raises(ValidationError, match="format must be csv or json"):
        smartplant_ingest.import_file(db, ACTOR, "IMP-W", weird)
    # Refused files create no batch.
    assert db.query_one("SELECT COUNT(*) AS n FROM smartplant_import_batches")["n"] == 0


def test_manual_reading_duplicate_and_range(db: Database) -> None:
    sensors(db)
    temp_series(db)
    with pytest.raises(ConflictError, match="already has that reading"):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T00:00:00", 60_000)
    with pytest.raises(ValidationError, match="already has raw 60000"):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T00:00:00", 61_000)
    with pytest.raises(ValidationError, match="outside plausible range"):
        smartplant_ingest.add_reading(db, ACTOR, "TEMP-1", "2027-03-01T09:00:00", 130_000)
    late = smartplant_ingest.add_reading(
        db, ACTOR, "TEMP-1", "2027-02-01T00:00:00", 55_000, quality="suspect"
    )
    assert late["late"] == 1 and late["quality"] == "suspect"
