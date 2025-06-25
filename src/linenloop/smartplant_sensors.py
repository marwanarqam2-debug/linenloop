"""Sensor registry and calibration.

A sensor sits at a plant and usually on a machine in that plant; its
kind fixes the canonical unit and hard physical range, the operator
states a plausible range inside it, and a linear calibration (gain
bps, offset milli-units) applies at ingest. Calibration is a recorded
event: reference vs observed, drift computed exactly, offset shifted
by the drift so the corrected reading lands on the reference. Drift
beyond tolerance fails and degrades the sensor until a passing
calibration; past readings keep their ingested values.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.machines import get_machine
from linenloop.plants import get_plant
from linenloop.records import check_transition, record_status_change
from linenloop.smartplant_common import (
    KIND_SPECS,
    SENSOR_KINDS,
    SENSOR_STATUSES,
    audit,
    calibrated,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    require_milli,
    stamp,
)

_SELECT = (
    "SELECT x.*, p.code AS plant_code, m.code AS machine_code"
    " FROM smartplant_sensors x JOIN plants p ON p.id = x.plant_id"
    " LEFT JOIN machines m ON m.id = x.machine_id"
)
_TRANSITIONS = {
    "active": ("degraded", "offline", "retired"),
    "degraded": ("active", "offline", "retired"),
    "offline": ("active", "retired"),
    "retired": (),
}


@mutation
def add_sensor(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    name: str,
    kind: str,
    min_value_milli: int,
    max_value_milli: int,
    machine_code: str = "",
    location: str = "",
    sample_interval_seconds: int = 60,
    calibration_offset_milli: int = 0,
    calibration_gain_bps: int = 10_000,
    calibration_due_on: str = "",
    installed_on: str = "",
) -> Row:
    """Register a sensor; kind, plant and plausible range are explicit."""
    code = v.require_code(code, "sensor code")
    kind = v.require_choice(kind, SENSOR_KINDS, "sensor kind")
    unit, hard_min, hard_max = KIND_SPECS[kind]
    low = require_milli(min_value_milli, "minimum value")
    high = require_milli(max_value_milli, "maximum value")
    if low >= high:
        raise ValidationError(f"plausible range is empty: {low}..{high} milli-{unit}")
    if low < hard_min or high > hard_max:
        raise ValidationError(
            f"plausible range {low}..{high} exceeds the physical range"
            f" for {kind} ({hard_min}..{hard_max} milli-{unit})"
        )
    plant = get_plant(db, plant_code)
    if plant["status"] != "active":
        raise StateError(f"plant {plant_code} is {plant['status']}; sensors need an active plant")
    machine_id: int | None = None
    if machine_code:
        machine = get_machine(db, machine_code)
        if int(machine["plant_id"]) != int(plant["id"]):
            raise ValidationError(
                f"machine {machine_code} is at plant {machine['plant_code']}, not {plant_code}"
            )
        machine_id = int(machine["id"])
    due = (
        v.parse_date(calibration_due_on, "calibration due date").isoformat()
        if calibration_due_on
        else ""
    )
    installed = v.parse_date(installed_on, "installed date").isoformat() if installed_on else ""
    create_row(
        db,
        actor,
        "smartplant_sensors",
        "smartplant_sensor",
        "sensor",
        {
            "code": code,
            "plant_id": plant["id"],
            "machine_id": machine_id,
            "name": v.require_text(name, "name"),
            "kind": kind,
            "unit": unit,
            "location": v.optional_text(location, "location"),
            "status": "active",
            "sample_interval_seconds": v.require_strict_int(
                sample_interval_seconds, "sample interval seconds", 1, 86_400
            ),
            "min_value_milli": low,
            "max_value_milli": high,
            "calibration_offset_milli": require_milli(
                calibration_offset_milli, "calibration offset"
            ),
            "calibration_gain_bps": v.require_strict_int(
                calibration_gain_bps, "calibration gain bps", 1, 100_000
            ),
            "calibrated_on": "",
            "calibration_due_on": due,
            "installed_on": installed,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "kind": kind, "plant": plant_code},
    )
    return get_sensor(db, code)


def get_sensor(db: Database, code: str) -> Row:
    return get_row(db, _SELECT, code, "sensor")


def list_sensors(
    db: Database,
    plant_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned_status = v.check_listing(limit, status, SENSOR_STATUSES)
    cleaned_kind = v.require_choice(kind, SENSOR_KINDS, "kind") if kind else None
    return list_rows(
        db,
        _SELECT,
        "x.code",
        limit,
        ("p.code", plant_code),
        ("x.kind", cleaned_kind),
        ("x.status", cleaned_status),
    )


@mutation
def set_sensor_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Degrade, take offline, restore or retire a sensor; retired is terminal.

    A sensor with active alert rules or maintenance models cannot
    retire under them: the rules would silently stop watching.
    """
    status = v.require_choice(status, SENSOR_STATUSES, "status")
    row = get_sensor(db, code)
    check_transition(str(row["status"]), status, _TRANSITIONS, "sensor", code)
    if status == "retired":
        watchers = db.query_one(
            "SELECT (SELECT COUNT(*) FROM smartplant_alert_rules"
            " WHERE sensor_id = ? AND status = 'active')"
            " + (SELECT COUNT(*) FROM smartplant_maintenance_models"
            " WHERE sensor_id = ? AND status = 'active') AS n",
            (row["id"], row["id"]),
        )
        if watchers and int(watchers["n"]):
            raise StateError(
                f"sensor {code} still feeds {watchers['n']} active rule(s)/model(s);"
                " disable them first"
            )
    record_status_change(db, actor, "smartplant_sensors", "smartplant_sensor", code, row, status)
    return get_sensor(db, code)


def require_live_sensor(db: Database, code: str) -> Row:
    """The sensor row, refusing retired sensors for new readings."""
    row = get_sensor(db, code)
    if row["status"] == "retired":
        raise StateError(f"sensor {code} is retired; it takes no new readings")
    return row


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
