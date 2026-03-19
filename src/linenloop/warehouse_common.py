"""Shared plumbing for the warehouse round (data II).

Source datasets, columns, measures and dimensions come only from
the report catalogue allowlist (:data:`linenloop.report_datasets.
DATASETS`): an export mapping or a metric formula can name nothing
the catalogue has not already curated, so identifiers interpolated
into export and aggregation queries are code, never operator text,
and every value stays a bound parameter. Coercion is a closed
matrix from a source type to a target type; money crosses as
integer cents or milli-units, never as a float of dollars.
Rendering is deterministic -- mapping order, ``\\n`` line endings,
minimal CSV quoting, compact JSON lines -- and the checksum is
SHA-256 over the exact payload bytes, so the same source rows
always ledger the same run. Segregation of duties is one helper:
whoever drafted a metric or a contract version is never who
certifies or publishes it.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from collections.abc import Mapping, Sequence
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    stamp,
)
from linenloop.report_datasets import DATASETS, Dataset
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "COERCIONS",
    "TARGET_TYPES",
    "audit",
    "checksum_text",
    "coerce_value",
    "create_row",
    "dataset_or_refuse",
    "fetch_coded",
    "insert_child_row",
    "list_rows",
    "party_code",
    "ratio_bps",
    "render_payload",
    "require_bps",
    "require_cents",
    "require_count",
    "require_identifier",
    "require_second_person",
    "round_div",
    "source_column_type",
    "stamp",
    "validate_coercion",
]

CHILD_TABLES = frozenset(
    {
        "warehouse_job_columns",
        "warehouse_metric_dimensions",
        "warehouse_metric_usage",
        "warehouse_contract_columns",
        "warehouse_compatibility_changes",
        "warehouse_contract_checks",
    }
)
MAX_CENTS = 10**12
TARGET_TYPES = ("integer", "cents", "milli", "text", "date")
# (source type, target type) -> the coercions that may bridge them.
COERCIONS: dict[tuple[str, str], tuple[str, ...]] = {
    ("number", "integer"): ("identity",),
    ("number", "cents"): ("identity",),
    ("number", "milli"): ("scale1000",),
    ("number", "text"): ("to_text",),
    ("text", "text"): ("identity", "upper", "lower", "trim"),
    ("text", "integer"): ("parse_int",),
    ("text", "date"): ("parse_date",),
    ("date", "date"): ("identity",),
    ("date", "text"): ("to_text",),
    ("date", "integer"): ("date_to_days",),
}
_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_EPOCH = date(1970, 1, 1)

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def party_code(value: str, field: str) -> str:
    """A producer/consumer/owner reference as a coded string."""
    return v.require_code(value, field)


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the approver is never the originator."""
    if actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} originated it")


def require_identifier(value: str, field: str) -> str:
    """A target/contract column name: a plain lowercase identifier."""
    cleaned = value.strip()
    if not _IDENTIFIER_RE.match(cleaned):
        raise ValidationError(
            f"{field} must be a lowercase identifier (letters, digits, '_'): {value!r}"
        )
    return cleaned


def dataset_or_refuse(key: str) -> Dataset:
    """The catalogue dataset named ``key``, or a loud refusal."""
    cleaned = key.strip()
    if cleaned not in DATASETS:
        raise ValidationError(f"dataset must be one of {', '.join(sorted(DATASETS))}: {key!r}")
    return DATASETS[cleaned]


def source_column_type(dataset: Dataset, column: str, field: str = "source column") -> str:
    """The catalogue type of one source column, allowlist-checked."""
    if column not in dataset.columns:
        raise ValidationError(
            f"{field} must be a {dataset.key} column ({', '.join(dataset.columns)}): {column!r}"
        )
    return dataset.columns[column][0]


def validate_coercion(
    source_column: str, source_type: str, target_type: str, coercion: str
) -> tuple[str, str]:
    """Check one mapping's target type and coercion against the matrix.

    A ``cents`` target only accepts a source column that is itself
    cents (named ``*_cents``): relabelling a plain count as money
    is exactly the silent unit error this layer exists to prevent.
    """
    target = v.require_choice(target_type, TARGET_TYPES, "target type")
    allowed = COERCIONS.get((source_type, target), ())
    if not allowed:
        raise ValidationError(
            f"no coercion bridges {source_type} to {target};"
            f" source column {source_column} cannot land as {target}"
        )
    chosen = v.require_choice(coercion, allowed, "coercion")
    if target == "cents" and not source_column.endswith("_cents"):
        raise ValidationError(f"target type cents needs a *_cents source column: {source_column!r}")
    return target, chosen


def coerce_value(value: object, coercion: str, column: str) -> int | str:
    """Apply one coercion to a non-null source value, exactly.

    ``parse_int`` and ``parse_date`` are where a run can genuinely
    fail on dirty source text; the refusal names the column and
    the offending value so the failed run ledger explains itself.
    """
    if coercion == "identity":
        if isinstance(value, bool) or not isinstance(value, (int, str)):
            raise ValidationError(f"column {column}: cannot export {value!r} unchanged")
        return value
    if coercion == "scale1000":
        if type(value) is not int:
            raise ValidationError(f"column {column}: scale1000 needs an integer: {value!r}")
        return value * 1000
    if coercion == "to_text":
        return str(value)
    if coercion in ("upper", "lower", "trim"):
        text = str(value)
        return {"upper": text.upper(), "lower": text.lower(), "trim": text.strip()}[coercion]
    if coercion == "parse_int":
        text = str(value).strip()
        try:
            return int(text)
        except ValueError:
            raise ValidationError(
                f"column {column}: {value!r} does not parse as an integer"
            ) from None
    if coercion == "parse_date":
        return v.parse_date(str(value), f"column {column}").isoformat()
    if coercion == "date_to_days":
        return (v.parse_date(str(value), f"column {column}") - _EPOCH).days
    raise ValidationError(f"unknown coercion: {coercion!r}")


def render_payload(
    format_: str, columns: Sequence[str], rows: Sequence[Mapping[str, object]]
) -> str:
    """Deterministic CSV or JSON-lines text for coerced rows.

    Column order is the mapping order; CSV quoting is the stdlib
    minimal rule with ``\\n`` endings; JSON lines keep mapping
    order with compact separators. Null renders empty in CSV and
    ``null`` in JSON lines. The same rows always render the same
    bytes, which is what makes the run checksum meaningful.
    """
    if format_ == "jsonl":
        lines = [
            json.dumps({name: row.get(name) for name in columns}, separators=(",", ":"))
            for row in rows
        ]
        return "".join(line + "\n" for line in lines)
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(list(columns))
    for row in rows:
        writer.writerow(["" if row.get(name) is None else row.get(name) for name in columns])
    return buffer.getvalue()


def checksum_text(payload: str) -> str:
    """SHA-256 hex digest of the exact payload bytes."""
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_coded_row(db, select, code, label)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    return create_coded(db, actor, table, entity, label, values, detail)


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


insert_child_row = child_inserter(CHILD_TABLES)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)
