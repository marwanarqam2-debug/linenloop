"""Telemetry file parsing: CSV/JSON shapes and per-row field validation.

Parsing is split from ingestion so the file formats can be read (and
tested) without a database. Every row becomes a plain record plus
its raw text; :func:`row_fields` validates one record into
(sensor_code, observed_at, raw_milli, quality) or raises
:class:`RowFailure` with the typed error code the batch records.
Integer milli-units only: JSON floats/bools and CSV decimals fail.
"""

from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

from linenloop.errors import ValidationError
from linenloop.smartplant_common import QUALITIES, moment_text, parse_moment, require_milli

INT_RE = re.compile(r"^-?\d+$")
CSV_COLUMNS = {"sensor_code", "observed_at", "value_milli", "quality"}
JSON_KEYS = {"sensor_code", "sensor", "observed_at", "value_milli", "quality"}


class RowFailure(Exception):
    """One row's typed failure; collected, never raised past the batch."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.message = message


def parse_csv(text: str) -> list[tuple[int, dict[str, Any], str]]:
    reader = csv.DictReader(io.StringIO(text))
    header = [name.strip() for name in (reader.fieldnames or [])]
    if not {"sensor_code", "observed_at", "value_milli"} <= set(header):
        raise ValidationError(
            "CSV header must include sensor_code,observed_at,value_milli"
            f" (got {','.join(header) or 'nothing'})"
        )
    extra = set(header) - CSV_COLUMNS
    if extra:
        raise ValidationError(f"CSV header has unknown column(s): {', '.join(sorted(extra))}")
    rows: list[tuple[int, dict[str, Any], str]] = []
    for number, record in enumerate(reader, start=2):
        if record is None or all(not (value or "").strip() for value in record.values()):
            continue  # blank lines are layout, not data
        raw_text = ",".join(str(record.get(name) or "") for name in header)
        cleaned = {name: (record.get(name) or "").strip() for name in header}
        rows.append((number, cleaned, raw_text))
    return rows


def parse_json(text: str) -> list[tuple[int, dict[str, Any], str]]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"file is not valid JSON: {exc.msg}") from None
    if isinstance(parsed, dict) and set(parsed) == {"readings"}:
        parsed = parsed["readings"]
    if not isinstance(parsed, list):
        raise ValidationError("JSON telemetry must be a list of reading objects")
    rows: list[tuple[int, dict[str, Any], str]] = []
    for number, record in enumerate(parsed, start=1):
        raw_text = json.dumps(record, sort_keys=True, default=str)[:500]
        if not isinstance(record, dict):
            rows.append((number, {"_bad_row": True}, raw_text))
            continue
        rows.append((number, record, raw_text))
    return rows


def row_fields(record: dict[str, Any]) -> tuple[str, str, int, str]:
    """Validated (sensor_code, observed_at, raw_milli, quality) or RowFailure."""
    if record.get("_bad_row"):
        raise RowFailure("bad_row", "row is not an object")
    unknown = set(record) - JSON_KEYS
    if unknown:
        raise RowFailure("bad_row", f"unknown field(s): {', '.join(sorted(unknown))}")
    sensor_code = record.get("sensor_code", record.get("sensor"))
    observed_at = record.get("observed_at")
    raw = record.get("value_milli")
    quality = record.get("quality", "good")
    if sensor_code is None or observed_at is None or raw is None or raw == "":
        raise RowFailure("missing_field", "row needs sensor_code, observed_at and value_milli")
    if not isinstance(sensor_code, str) or not sensor_code.strip():
        raise RowFailure("missing_field", "sensor_code must be a non-blank string")
    if not isinstance(observed_at, str):
        raise RowFailure("bad_timestamp", f"observed_at must be text: {observed_at!r}")
    try:
        moment = parse_moment(observed_at, "observed_at")
    except ValidationError as exc:
        raise RowFailure("bad_timestamp", exc.message) from None
    if isinstance(raw, str):
        if not INT_RE.match(raw.strip()):
            raise RowFailure("bad_value", f"value_milli must be an integer: {raw!r}")
        raw_value = int(raw.strip())
    elif type(raw) is int:
        raw_value = raw
    else:
        raise RowFailure(
            "bad_value", f"value_milli must be integer milli-units, not {type(raw).__name__}"
        )
    try:
        raw_value = require_milli(raw_value, "value_milli")
    except ValidationError as exc:
        raise RowFailure("bad_value", exc.message) from None
    if not isinstance(quality, str) or quality.strip().lower() not in QUALITIES:
        raise RowFailure("bad_quality", f"quality must be one of {', '.join(QUALITIES)}")
    return sensor_code.strip(), moment_text(moment), raw_value, quality.strip().lower()
