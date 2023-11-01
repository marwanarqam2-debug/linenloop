"""Connector source parsing and row conversion.

Split from :mod:`linenloop.connector_runs`: this module turns a
bounded source file into converted target values (or per-field
errors), that one owns transactions, savepoints and run history.
Conversion is where money discipline lives -- a JSON integer is
already cents, a string is a decimal amount, a float is refused --
so it is testable without a database.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from linenloop import validation as v
from linenloop.connectors import target_fields
from linenloop.errors import ValidationError
from linenloop.money import parse_cents
from linenloop.platform_common import MAX_SOURCE_BYTES, parse_json

MAX_ROWS = 5000
MAX_COLUMNS = 64
MAX_CELL_CHARS = 2000


def _parse_csv_source(text: str) -> tuple[list[str], list[tuple[int, dict[str, Any]]]]:
    reader = csv.reader(io.StringIO(text))
    raw_rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    if not raw_rows:
        raise ValidationError("connector source CSV is empty; expected a header row")
    header = [cell.strip() for cell in raw_rows[0]]
    if len(header) > MAX_COLUMNS:
        raise ValidationError(f"connector source has more than {MAX_COLUMNS} columns")
    if len(set(header)) != len(header):
        raise ValidationError("connector source CSV header has duplicate columns")
    if any(not name for name in header):
        raise ValidationError("connector source CSV header has a blank column name")
    rows: list[tuple[int, dict[str, Any]]] = []
    for index, raw in enumerate(raw_rows[1:], start=2):
        if len(raw) != len(header):
            raise ValidationError(
                f"connector source row {index} has {len(raw)} fields, header has {len(header)}"
            )
        rows.append((index, dict(zip(header, raw, strict=True))))
    return header, rows


def _parse_json_source(text: str) -> tuple[list[str], list[tuple[int, dict[str, Any]]]]:
    parsed = parse_json(text, "connector source", MAX_SOURCE_BYTES)
    if not isinstance(parsed, list):
        raise ValidationError("connector source JSON must be an array of objects")
    rows: list[tuple[int, dict[str, Any]]] = []
    columns: list[str] = []
    for index, item in enumerate(parsed, start=1):
        if not isinstance(item, dict):
            raise ValidationError(f"connector source row {index} is not a JSON object")
        if len(item) > MAX_COLUMNS:
            raise ValidationError(f"connector source row {index} has too many fields")
        for key, value in item.items():
            if isinstance(value, (dict, list)):
                raise ValidationError(f"connector source row {index} field {key} is not a scalar")
            if key not in columns:
                columns.append(key)
        rows.append((index, item))
    return columns, rows


def parse_source(
    source_format: str, text: str
) -> tuple[list[str], list[tuple[int, dict[str, Any]]]]:
    """Parse a source file into (columns, [(row_number, raw row)])."""
    columns, rows = _parse_csv_source(text) if source_format == "csv" else _parse_json_source(text)
    if len(rows) > MAX_ROWS:
        raise ValidationError(f"connector source has more than {MAX_ROWS} rows")
    for row_number, row in rows:
        for key, value in row.items():
            if isinstance(value, str) and len(value) > MAX_CELL_CHARS:
                raise ValidationError(
                    f"connector source row {row_number} field {key} exceeds"
                    f" {MAX_CELL_CHARS} characters"
                )
    return columns, rows


def _convert(field: str, kind: str, transform: str, value: Any) -> Any:
    """Convert one raw cell to the target kind, or raise naming it."""
    if kind == "text":
        if isinstance(value, bool) or not isinstance(value, (str, int)):
            raise ValidationError(f"{field} must be text: {value!r}")
        text = str(value)
        if transform == "upper":
            return text.strip().upper()
        if transform == "lower":
            return text.strip().lower()
        return text.strip()
    if kind == "int":
        if isinstance(value, bool):
            raise ValidationError(f"{field} must be a whole number: {value!r}")
        if isinstance(value, int):
            return value
        try:
            return int(str(value).strip())
        except ValueError:
            raise ValidationError(f"{field} must be a whole number: {value!r}") from None
    if kind == "cents":
        # A JSON integer is already cents; a string is a decimal
        # amount ("1.85"), matching CSV interchange. A float is
        # refused: money never travels through binary floating point.
        if isinstance(value, (bool, float)):
            raise ValidationError(f"{field} must be integer cents or a decimal string")
        if isinstance(value, int):
            return value
        return parse_cents(str(value), field)
    if kind == "date":
        return v.parse_date(str(value), field).isoformat()
    if kind == "bool":
        if isinstance(value, bool):
            return value
        lowered = str(value).strip().lower()
        if lowered in ("true", "1", "yes"):
            return True
        if lowered in ("false", "0", "no"):
            return False
        raise ValidationError(f"{field} must be true or false: {value!r}")
    raise ValidationError(f"{field} has unknown kind {kind!r}")  # pragma: no cover


def convert_row(
    entity: str, mapping: dict[str, dict[str, Any]], raw: dict[str, Any]
) -> tuple[dict[str, Any], list[tuple[str, str]]]:
    """Map one raw row to target values, collecting field errors."""
    fields = target_fields(entity)
    values: dict[str, Any] = {}
    errors: list[tuple[str, str]] = []
    for field, spec in mapping.items():
        kind, required = fields[field]
        raw_value = raw.get(spec["source"]) if "source" in spec else None
        blank = raw_value is None or (isinstance(raw_value, str) and not raw_value.strip())
        if blank:
            if "default" in spec:
                raw_value = spec["default"]
            elif required:
                errors.append((field, f"{field} is required but blank"))
                continue
            else:
                values[field] = None
                continue
        try:
            values[field] = _convert(field, kind, spec.get("transform", ""), raw_value)
        except ValidationError as exc:
            errors.append((field, exc.message))
    return values, errors
