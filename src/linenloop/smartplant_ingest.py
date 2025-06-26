"""Telemetry ingestion: file import, dedupe, out-of-order handling.

Gateways export files, so telemetry enters as CSV (header
``sensor_code,observed_at,value_milli[,quality]``) or JSON (a list of
objects with the same keys, or wrapped under ``readings``). Values
are integer milli-units in both: a JSON float or CSV decimal is a
per-row failure, never a coercion. Each import is one coded batch in
one transaction: good rows commit, bad rows become typed failures
(``unknown_sensor``, ``bad_timestamp``, ``bad_value``,
``out_of_range``, ``duplicate_conflict``, ``sensor_retired``,
``bad_quality``, ``missing_field``, ``bad_row``) with row number and
raw text, counters mirror the outcome, and ``has_failures`` makes
the CLI exit 1 on a partial import. Dedupe is by (sensor,
timestamp): exact re-imports count as duplicates, a different raw
value at the same instant is a conflict for a human. Late rows are
accepted and flagged; rollups rebuild on demand.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, EnvironmentError_, ValidationError
from linenloop.smartplant_common import (
    QUALITIES,
    audit,
    calibrated,
    create_row,
    get_row,
    insert_child_row,
    list_rows,
    moment_text,
    parse_moment,
    stamp,
)
from linenloop.smartplant_ingest_parse import RowFailure, parse_csv, parse_json, row_fields
from linenloop.smartplant_sensors import get_sensor, require_live_sensor

_BATCH_SELECT = "SELECT x.* FROM smartplant_import_batches x"
_READING_SELECT = (
    "SELECT x.*, s.code AS sensor_code, s.kind AS sensor_kind, s.unit AS unit"
    " FROM smartplant_readings x JOIN smartplant_sensors s ON s.id = x.sensor_id"
)
_MAX_ROWS = 100_000
_MAX_BYTES = 20_000_000


def _ingest_row(
    db: Database,
    sensors: dict[str, Row | None],
    record: dict[str, Any],
    batch_id: int | None,
) -> str:
    """Insert one reading; return imported/duplicate/out_of_order outcome."""
    sensor_code, observed_at, raw_value, quality = row_fields(record)
    if sensor_code not in sensors:
        try:
            sensors[sensor_code] = get_sensor(db, sensor_code)
        except Exception:  # unknown code is row data, typed below
            sensors[sensor_code] = None
    sensor = sensors[sensor_code]
    if sensor is None:
        raise RowFailure("unknown_sensor", f"no such sensor: {sensor_code}")
    if sensor["status"] == "retired":
        raise RowFailure("sensor_retired", f"sensor {sensor_code} is retired")
    value = calibrated(
        raw_value, int(sensor["calibration_gain_bps"]), int(sensor["calibration_offset_milli"])
    )
    if value < int(sensor["min_value_milli"]) or value > int(sensor["max_value_milli"]):
        raise RowFailure(
            "out_of_range",
            f"calibrated value {value} milli-{sensor['unit']} outside plausible range"
            f" {sensor['min_value_milli']}..{sensor['max_value_milli']} for {sensor_code}",
        )
    existing = db.query_one(
        "SELECT raw_value_milli FROM smartplant_readings WHERE sensor_id = ? AND observed_at = ?",
        (sensor["id"], observed_at),
    )
    if existing is not None:
        if int(existing["raw_value_milli"]) == raw_value:
            return "duplicate"
        raise RowFailure(
            "duplicate_conflict",
            f"{sensor_code} already has raw {existing['raw_value_milli']}"
            f" at {observed_at}, row says {raw_value}",
        )
    latest = db.query_one(
        "SELECT MAX(observed_at) AS latest FROM smartplant_readings WHERE sensor_id = ?",
        (sensor["id"],),
    )
    late = 1 if latest and latest["latest"] and observed_at < str(latest["latest"]) else 0
    insert_child_row(
        db,
        "smartplant_readings",
        {
            "sensor_id": sensor["id"],
            "batch_id": batch_id,
            "observed_at": observed_at,
            "raw_value_milli": raw_value,
            "value_milli": value,
            "quality": quality,
            "late": late,
            "created_at": stamp(),
        },
    )
    return "out_of_order" if late else "imported"


@mutation
def import_file(
    db: Database,
    actor: str,
    code: str,
    path: str,
    format: str = "",
    source_name: str = "",
) -> dict[str, object]:
    """Import one CSV/JSON telemetry file as a coded, audited batch."""
    code = v.require_code(code, "import batch code")
    file_path = Path(path)
    fmt = format.strip().lower() or file_path.suffix.lstrip(".").lower()
    if fmt not in ("csv", "json"):
        raise ValidationError(f"format must be csv or json: {format or file_path.suffix!r}")
    try:
        raw_bytes = file_path.read_bytes()
    except OSError as exc:
        raise EnvironmentError_(f"cannot read telemetry file {path}: {exc}") from exc
    if len(raw_bytes) > _MAX_BYTES:
        raise ValidationError(f"telemetry file exceeds {_MAX_BYTES} bytes: {path}")
    try:
        text = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValidationError(f"telemetry file is not UTF-8 text: {path}") from None
    rows = parse_csv(text) if fmt == "csv" else parse_json(text)
    if not rows:
        raise ValidationError(f"telemetry file has no data rows: {path}")
    if len(rows) > _MAX_ROWS:
        raise ValidationError(f"telemetry file exceeds {_MAX_ROWS} rows: {path}")
    batch_id = create_row(
        db,
        actor,
        "smartplant_import_batches",
        "smartplant_import",
        "import batch",
        {
            "code": code,
            "source_name": v.optional_text(source_name, "source name") or file_path.name,
            "format": fmt,
            "status": "completed",
            "rows_total": len(rows),
            "rows_imported": 0,
            "rows_duplicate": 0,
            "rows_failed": 0,
            "rows_out_of_order": 0,
            "actor": actor,
            "created_at": stamp(),
        },
        {"code": code, "format": fmt, "rows_total": len(rows)},
    )
    sensors: dict[str, Row | None] = {}
    counts = {"imported": 0, "duplicate": 0, "out_of_order": 0, "failed": 0}
    failures: list[dict[str, object]] = []
    for number, record, raw_text in rows:
        try:
            outcome = _ingest_row(db, sensors, record, batch_id)
        except RowFailure as failure:
            counts["failed"] += 1
            failures.append(
                {"row_number": number, "error_code": failure.error_code, "message": failure.message}
            )
            insert_child_row(
                db,
                "smartplant_import_failures",
                {
                    "batch_id": batch_id,
                    "row_number": number,
                    "error_code": failure.error_code,
                    "message": failure.message,
                    "raw_text": raw_text[:500],
                },
            )
        else:
            counts[outcome] += 1
            if outcome == "out_of_order":
                counts["imported"] += 1
    imported = counts["imported"]
    status = (
        "completed"
        if counts["failed"] == 0
        else ("partial" if imported or counts["duplicate"] else "failed")
    )
    db.execute(
        "UPDATE smartplant_import_batches SET status = ?, rows_imported = ?,"
        " rows_duplicate = ?, rows_failed = ?, rows_out_of_order = ? WHERE id = ?",
        (status, imported, counts["duplicate"], counts["failed"], counts["out_of_order"], batch_id),
    )
    audit(
        db,
        actor,
        "smartplant_import.complete",
        "smartplant_import",
        batch_id,
        {
            "code": code,
            "status": status,
            "imported": imported,
            "duplicate": counts["duplicate"],
            "failed": counts["failed"],
            "out_of_order": counts["out_of_order"],
        },
    )
    batch = get_import(db, code)
    return {
        **batch,
        "failures": failures,
        "has_failures": counts["failed"] > 0,
    }


def get_import(db: Database, code: str) -> Row:
    return get_row(db, _BATCH_SELECT, code, "import batch")


def list_import_failures(db: Database, code: str, limit: int = 500) -> list[Row]:
    batch = get_import(db, code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT f.*, b.code AS batch_code FROM smartplant_import_failures f"
        " JOIN smartplant_import_batches b ON b.id = f.batch_id"
        " WHERE f.batch_id = ? ORDER BY f.row_number LIMIT ?",
        (batch["id"], limit),
    )


@mutation
def add_reading(
    db: Database,
    actor: str,
    sensor_code: str,
    observed_at: str,
    raw_value_milli: int,
    quality: str = "good",
) -> Row:
    """Record one reading by hand (a spot check, a corrected gateway gap).

    Duplicates refuse here rather than counting silently: a human
    typing a reading that already exists should be told.
    """
    sensor = require_live_sensor(db, sensor_code)
    record = {
        "sensor_code": sensor_code,
        "observed_at": observed_at,
        "value_milli": raw_value_milli,
        "quality": quality,
    }
    try:
        outcome = _ingest_row(db, {sensor_code: sensor}, record, None)
    except RowFailure as failure:
        raise ValidationError(failure.message) from None
    if outcome == "duplicate":
        raise ConflictError(f"{sensor_code} already has that reading at {observed_at}")
    audit(
        db,
        actor,
        "smartplant_reading.add",
        "smartplant_sensor",
        int(sensor["id"]),
        {"code": sensor_code, "observed_at": observed_at, "late": outcome == "out_of_order"},
    )
    row = db.query_one(
        f"{_READING_SELECT} WHERE x.sensor_id = ? AND x.observed_at = ?",
        (sensor["id"], moment_text(parse_moment(observed_at, "observed_at"))),
    )
    return cast(Row, row)  # just inserted in this transaction


def list_readings(
    db: Database,
    sensor_code: str,
    quality: str | None = None,
    limit: int = 500,
) -> list[Row]:
    sensor = get_sensor(db, sensor_code)
    cleaned = v.check_listing(limit, quality, QUALITIES)
    return list_rows(
        db,
        _READING_SELECT,
        "x.observed_at, x.id",
        limit,
        ("x.sensor_id", int(sensor["id"])),
        ("x.quality", cleaned),
    )
