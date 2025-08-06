"""Sensor calibration events and drift."""

from __future__ import annotations

from datetime import date, timedelta
from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.smartplant_common import (
    audit,
    calibrated,
    insert_child_row,
    require_milli,
    stamp,
)
from linenloop.smartplant_sensors import get_sensor, require_live_sensor


@mutation
def record_calibration(
    db: Database,
    actor: str,
    sensor_code: str,
    on_date: str,
    reference_milli: int,
    observed_milli: int,
    tolerance_milli: int,
    interval_days: int = 180,
    note: str = "",
) -> Row:
    """Calibrate against a reference and shift the offset by the drift.

    ``observed_milli`` is the raw value the sensor reported while the
    reference was applied. The corrected value under the current
    calibration is compared with the reference; the offset then moves
    by exactly that drift, so the same raw value would now read the
    reference. A drift beyond tolerance is a failed calibration: the
    offset still moves (the sensor is now right at this point), but
    the sensor is marked degraded until a passing calibration.
    """
    sensor = require_live_sensor(db, sensor_code)
    on = v.parse_date(on_date, "calibration date")
    reference = require_milli(reference_milli, "reference value")
    observed = require_milli(observed_milli, "observed value")
    tolerance = v.require_strict_int(tolerance_milli, "tolerance", 0, 10**9)
    interval = v.require_strict_int(interval_days, "calibration interval days", 1, 3650)
    offset_before = int(sensor["calibration_offset_milli"])
    corrected = calibrated(observed, int(sensor["calibration_gain_bps"]), offset_before)
    drift = corrected - reference
    result = "pass" if abs(drift) <= tolerance else "fail"
    offset_after = offset_before - drift
    due = (on + timedelta(days=interval)).isoformat()
    new_status = str(sensor["status"])
    if result == "fail" and new_status == "active":
        new_status = "degraded"
    elif result == "pass" and new_status == "degraded":
        new_status = "active"
    calibration_id = insert_child_row(
        db,
        "smartplant_calibrations",
        {
            "sensor_id": sensor["id"],
            "on_date": on.isoformat(),
            "reference_milli": reference,
            "observed_milli": observed,
            "corrected_milli": corrected,
            "drift_milli": drift,
            "tolerance_milli": tolerance,
            "result": result,
            "offset_before_milli": offset_before,
            "offset_after_milli": offset_after,
            "actor": actor,
            "note": v.optional_text(note, "note"),
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE smartplant_sensors SET calibration_offset_milli = ?,"
        " calibrated_on = ?, calibration_due_on = ?, status = ? WHERE id = ?",
        (offset_after, on.isoformat(), due, new_status, sensor["id"]),
    )
    audit(
        db,
        actor,
        "smartplant_sensor.calibrate",
        "smartplant_sensor",
        int(sensor["id"]),
        {"code": sensor_code, "drift_milli": drift, "result": result, "due_on": due},
    )
    row = db.query_one(
        "SELECT c.*, s.code AS sensor_code FROM smartplant_calibrations c"
        " JOIN smartplant_sensors s ON s.id = c.sensor_id WHERE c.id = ?",
        (calibration_id,),
    )
    row = cast(Row, row)  # just inserted in this transaction
    row["calibration_due_on"] = due
    row["sensor_status"] = new_status
    return row


def list_calibrations(db: Database, sensor_code: str, limit: int = 500) -> list[Row]:
    sensor = get_sensor(db, sensor_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT c.*, s.code AS sensor_code FROM smartplant_calibrations c"
        " JOIN smartplant_sensors s ON s.id = c.sensor_id"
        " WHERE c.sensor_id = ? ORDER BY c.on_date, c.id LIMIT ?",
        (sensor["id"], limit),
    )


def calibration_due(db: Database, as_of: str, limit: int = 500) -> dict[str, object]:
    """Live sensors whose calibration is due on or before ``as_of``.

    Sensors with no due date recorded are listed separately: an
    unknown calibration state is not the same as a current one.
    ``has_overdue`` is the CLI's negative answer.
    """
    on = v.parse_date(as_of, "as of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT x.code, x.kind, x.status, x.calibrated_on, x.calibration_due_on,"
        " p.code AS plant_code FROM smartplant_sensors x"
        " JOIN plants p ON p.id = x.plant_id"
        " WHERE x.status <> 'retired' AND x.calibration_due_on <> ''"
        " AND x.calibration_due_on <= ? ORDER BY x.calibration_due_on, x.code LIMIT ?",
        (on.isoformat(), limit),
    )
    for row in rows:
        due = date.fromisoformat(str(row["calibration_due_on"]))
        row["days_overdue"] = (on - due).days
    unknown = db.query(
        "SELECT x.code, x.kind, x.status FROM smartplant_sensors x"
        " WHERE x.status <> 'retired' AND x.calibration_due_on = ''"
        " ORDER BY x.code LIMIT ?",
        (limit,),
    )
    return {
        "as_of": on.isoformat(),
        "due": rows,
        "due_count": len(rows),
        "unknown_due": unknown,
        "unknown_count": len(unknown),
        "has_overdue": bool(rows),
    }
