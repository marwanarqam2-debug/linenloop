"""Data-quality rules, runs and quarantine over the core tables.

Rules are data, so they get the same closed-world treatment as report
definitions: a rule names a table and column only from the allowlist
derived from the report catalogue (plus ``suppliers`` and ``plants``
as orphan parents), the kind is one of a fixed set, and every
threshold is a bound parameter. There is deliberately no free-form
SQL kind: a rule an operator can paste SQL into is a shell, not a
check. The kinds cover the failures this schema can actually suffer
-- blanks where the domain promised values, duplicates where a code
should be unique, numbers out of range, foreign keys pointing
nowhere, and rows nobody has touched for too long.

A run records how many rows it checked and how many violated, and
quarantines the violating row ids (capped, with the cap recorded) so
a human can accept or fix them. Quarantine never edits the offending
row itself: deciding is bookkeeping, fixing happens in the domain.
"""

from __future__ import annotations

import json
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code, list_coded
from linenloop.report_datasets import DATASETS

RULE_KINDS = ("not_null", "unique", "range", "orphan", "stale", "duplicate_code")
RULE_STATUSES = ("active", "retired")
RUN_STATUSES = ("pass", "fail", "error")
QUARANTINE_STATUSES = ("open", "accepted", "fixed")
MAX_QUARANTINE_PER_RUN = 1000
SAMPLE_ROW_IDS = 20

# table -> {column: type}. Built from the catalogue so a column added
# for reporting becomes checkable, and nothing else does. Suppliers
# and plants appear only so purchase orders and pieces can orphan-
# check against them; they are not report datasets.
_TABLE_COLUMNS: dict[str, dict[str, str]] = {
    ds.table: {name: kind for name, (kind, _label) in ds.columns.items()}
    for ds in DATASETS.values()
}
_TABLE_COLUMNS["suppliers"] = {"id": "number", "code": "text", "name": "text", "status": "text"}
_TABLE_COLUMNS["plants"] = {"id": "number", "code": "text", "name": "text", "status": "text"}
DQ_TABLES = tuple(sorted(_TABLE_COLUMNS))


def validate_table(name: object) -> str:
    if not isinstance(name, str) or name not in _TABLE_COLUMNS:
        raise ValidationError(f"table must be one of {', '.join(DQ_TABLES)}: {name!r}")
    return next(key for key in _TABLE_COLUMNS if key == name)


def _column(table: str, name: object, field: str = "column") -> str:
    columns = _TABLE_COLUMNS[table]
    if not isinstance(name, str) or name not in columns:
        raise ValidationError(
            f"{field} is not a column of {table} ({', '.join(columns)}): {name!r}"
        )
    return next(key for key in columns if key == name)


def _quote(identifier: str) -> str:
    return '"' + identifier.replace('"', '""') + '"'


def _row_id_expr(table: str) -> str:
    """The identity quarantined for a violating row.

    Tables with an ``id`` use it; ``stock_balances`` and
    ``delivery_lines`` have composite keys and no id, so the SQLite
    rowid stands in -- stable enough to find the row again.
    """
    return '"id"' if "id" in _TABLE_COLUMNS[table] else "rowid"


def _validate_params(
    kind: str, table: str, column: str | None, params: dict[str, Any]
) -> tuple[str | None, dict[str, Any]]:
    """Validate kind-specific shape; returns (column, clean params)."""
    if kind == "duplicate_code":
        if params:
            raise ValidationError("duplicate_code takes no params")
        if "code" not in _TABLE_COLUMNS[table]:
            raise ValidationError(f"{table} has no code column to check for duplicates")
        return "code", {}
    if kind == "orphan":
        if set(params) != {"parent_table"}:
            raise ValidationError("orphan needs params {parent_table}")
        parent = validate_table(params["parent_table"])
        if "id" not in _TABLE_COLUMNS[parent]:
            raise ValidationError(f"parent table {parent} has no id column")
        if column is None:
            raise ValidationError("orphan needs the foreign-key column")
        if _TABLE_COLUMNS[table][column] != "number":
            raise ValidationError(f"orphan column {column} must be a number column")
        return column, {"parent_table": parent}
    if column is None:
        raise ValidationError(f"{kind} needs a column")
    column_type = _TABLE_COLUMNS[table][column]
    if kind in ("not_null", "unique"):
        if params:
            raise ValidationError(f"{kind} takes no params")
        return column, {}
    if kind == "range":
        if column_type != "number":
            raise ValidationError(f"range needs a number column, not {column} ({column_type})")
        if not set(params) <= {"min", "max"} or not params:
            raise ValidationError("range needs params with min and/or max")
        clean: dict[str, Any] = {}
        for key in ("min", "max"):
            if key in params:
                value = params[key]
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValidationError(f"range {key} must be an integer: {value!r}")
                clean[key] = value
        if "min" in clean and "max" in clean and clean["min"] > clean["max"]:
            raise ValidationError("range min must not exceed max")
        return column, clean
    # stale
    if column_type != "date":
        raise ValidationError(f"stale needs a date column, not {column} ({column_type})")
    if set(params) != {"max_age_days"}:
        raise ValidationError("stale needs params {max_age_days}")
    age = params["max_age_days"]
    if isinstance(age, bool) or not isinstance(age, int):
        raise ValidationError(f"max_age_days must be an integer: {age!r}")
    v.require_int(age, "max age days", 0, 36500)
    return column, {"max_age_days": age}


@mutation
def create_rule(
    db: Database,
    actor: str,
    code: str,
    name: str,
    kind: str,
    table: str,
    column: str | None = None,
    params: dict[str, Any] | None = None,
) -> Row:
    code = v.require_code(code, "rule code")
    name = v.require_text(name, "rule name")
    kind = v.require_choice(kind, RULE_KINDS, "rule kind")
    table = validate_table(table)
    checked_column = _column(table, column) if column is not None else None
    if params is not None and not isinstance(params, dict):
        raise ValidationError(f"params must be an object: {params!r}")
    checked_column, clean_params = _validate_params(kind, table, checked_column, params or {})
    ensure_new_code(db, "dq_rules", code, "data-quality rule")
    cursor = db.execute(
        "INSERT INTO dq_rules (code, name, kind, table_name, column_name, params,"
        " status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
        (
            code,
            name,
            kind,
            table,
            checked_column or "",
            json.dumps(clean_params, sort_keys=True),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "dq.rule_create",
        "dq_rule",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind, "table": table},
    )
    return get_rule(db, code)


def _present_rule(row: Row) -> Row:
    presented = dict(row)
    presented["params"] = json.loads(str(row["params"]))
    return presented


def get_rule(db: Database, code: str) -> Row:
    return _present_rule(
        fetch_by_code(db, "SELECT * FROM dq_rules WHERE code = ?", code, "rule", "rule code")
    )


def list_rules(
    db: Database,
    table: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if table is not None:
        table = validate_table(table)
    status = v.check_listing(limit, status, RULE_STATUSES)
    rows = list_coded(db, "dq_rules", limit, ("table_name", table), ("status", status))
    return [_present_rule(row) for row in rows]


@mutation
def retire_rule(db: Database, actor: str, code: str) -> Row:
    rule = get_rule(db, code)
    if rule["status"] == "retired":
        raise StateError(f"data-quality rule {code} is already retired")
    db.execute("UPDATE dq_rules SET status = 'retired' WHERE id = ?", (int(rule["id"]),))
    db.audit(actor, "dq.rule_retire", "dq_rule", int(rule["id"]), {"code": code})
    return get_rule(db, code)
