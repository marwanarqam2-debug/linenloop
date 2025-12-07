"""Data-quality rule execution: violation queries and run recording."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.data_quality import (
    _TABLE_COLUMNS,
    MAX_QUARANTINE_PER_RUN,
    RULE_KINDS,
    SAMPLE_ROW_IDS,
    _quote,
    _row_id_expr,
    _validate_params,
    get_rule,
    list_rules,
    validate_table,
)
from linenloop.db import Database, Row, mutation, require_actor, utc_now
from linenloop.errors import StateError, ValidationError


def _violation_query(rule: Row, as_of: date) -> tuple[str, tuple[Any, ...]]:
    """SQL selecting violating row ids for a rule, values bound.

    Identifiers come from the rule row, which was validated against
    the allowlist at creation and is re-validated here, because the
    database is not a trust boundary a stored string can cross twice.
    """
    kind = v.require_choice(str(rule["kind"]), RULE_KINDS, "rule kind")
    table = validate_table(str(rule["table_name"]))
    params: dict[str, Any] = rule["params"]
    column, params = _validate_params(kind, table, str(rule["column_name"]) or None, params)
    if column is None:  # every kind resolves to a column
        raise ValidationError(f"{kind} rule has no column")
    quoted_table = _quote(table)
    quoted_column = _quote(column)
    row_id = _row_id_expr(table)
    if kind == "not_null":
        # Blank text is as missing as NULL for the fields this guards.
        blank = f" OR TRIM({quoted_column}) = ''" if _TABLE_COLUMNS[table][column] == "text" else ""
        return (
            f"SELECT {row_id} AS row_id FROM {quoted_table}"  # noqa: S608
            f" WHERE {quoted_column} IS NULL{blank} ORDER BY row_id",
            (),
        )
    if kind in ("unique", "duplicate_code"):
        return (
            f"SELECT {row_id} AS row_id FROM {quoted_table}"  # noqa: S608
            f" WHERE {quoted_column} IS NOT NULL AND {quoted_column} IN"
            f" (SELECT {quoted_column} FROM {quoted_table}"
            f"  WHERE {quoted_column} IS NOT NULL"
            f"  GROUP BY {quoted_column} HAVING COUNT(*) > 1)"
            " ORDER BY row_id",
            (),
        )
    if kind == "range":
        clauses: list[str] = []
        values: list[Any] = []
        if "min" in params:
            clauses.append(f"{quoted_column} < ?")
            values.append(params["min"])
        if "max" in params:
            clauses.append(f"{quoted_column} > ?")
            values.append(params["max"])
        # NULLs are not range violations; not_null is the rule for them.
        return (
            f"SELECT {row_id} AS row_id FROM {quoted_table}"  # noqa: S608
            f" WHERE {' OR '.join(clauses)} ORDER BY row_id",
            tuple(values),
        )
    if kind == "orphan":
        parent = _quote(str(params["parent_table"]))
        return (
            f"SELECT {row_id} AS row_id FROM {quoted_table}"  # noqa: S608
            f" WHERE {quoted_column} IS NOT NULL AND NOT EXISTS"
            f' (SELECT 1 FROM {parent} WHERE {parent}."id" = {quoted_table}.{quoted_column})'
            " ORDER BY row_id",
            (),
        )
    # stale: never-touched (NULL) counts as stale, not as fresh.
    cutoff = (as_of - timedelta(days=int(params["max_age_days"]))).isoformat()
    return (
        f"SELECT {row_id} AS row_id FROM {quoted_table}"  # noqa: S608
        f" WHERE {quoted_column} IS NULL OR substr({quoted_column}, 1, 10) < ?"
        " ORDER BY row_id",
        (cutoff,),
    )


def _reason(rule: Row) -> str:
    kind = str(rule["kind"])
    column = str(rule["column_name"])
    params: dict[str, Any] = rule["params"]
    if kind == "not_null":
        return f"{column} is null or blank"
    if kind in ("unique", "duplicate_code"):
        return f"{column} is duplicated"
    if kind == "range":
        bounds = ", ".join(f"{key}={params[key]}" for key in sorted(params))
        return f"{column} out of range ({bounds})"
    if kind == "orphan":
        return f"{column} has no parent in {params['parent_table']}"
    return f"{column} older than {params['max_age_days']} days"


@mutation
def run_rule(db: Database, actor: str, code: str, as_of: str | None = None) -> Row:
    """Run one rule, record the run and quarantine violating rows.

    A rule whose stored shape no longer validates, or whose query
    fails, records an ``error`` run instead of raising: the run
    history is where broken checks belong, and ``run_all`` must not
    stop at the first one. Unknown rule codes still raise.
    """
    rule = get_rule(db, code)
    if rule["status"] == "retired":
        raise StateError(f"data-quality rule {code} is retired and cannot run")
    day = v.parse_date(as_of, "as-of date") if as_of else date.fromisoformat(utc_now()[:10])
    table = str(rule["table_name"])
    status = "pass"
    checked = 0
    violating: list[int] = []
    detail: dict[str, Any] = {"as_of": day.isoformat()}
    try:
        checked_table = validate_table(table)
        row = db.query_one(f"SELECT COUNT(*) AS n FROM {_quote(checked_table)}")  # noqa: S608
        checked = int(row["n"]) if row else 0
        sql, params = _violation_query(rule, day)
        violating = [int(r["row_id"]) for r in db.query(sql, params)]
        status = "fail" if violating else "pass"
    except (ValidationError, sqlite3.Error) as exc:
        status = "error"
        detail["error"] = exc.message if isinstance(exc, ValidationError) else str(exc)
    detail["sample_row_ids"] = violating[:SAMPLE_ROW_IDS]
    detail["quarantine_truncated"] = len(violating) > MAX_QUARANTINE_PER_RUN
    prior = db.query_one("SELECT COUNT(*) AS n FROM dq_runs WHERE rule_id = ?", (int(rule["id"]),))
    sequence = int(prior["n"]) + 1 if prior else 1
    run_code = f"{code}-{utc_now()[:10]}-{sequence}"
    now = utc_now()
    cursor = db.execute(
        "INSERT INTO dq_runs (code, rule_id, ran_at, checked, violations, status, detail)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            run_code,
            int(rule["id"]),
            now,
            checked,
            len(violating),
            status,
            json.dumps(detail, sort_keys=True),
        ),
    )
    run_id = int(cursor.lastrowid or 0)
    reason = _reason(rule)
    for row_id in violating[:MAX_QUARANTINE_PER_RUN]:
        db.execute(
            "INSERT INTO dq_quarantine (run_id, table_name, row_id, reason, status,"
            " created_at, decided_by, decided_at) VALUES (?, ?, ?, ?, 'open', ?, '', NULL)",
            (run_id, table, row_id, reason, now),
        )
    db.audit(
        actor,
        "dq.run",
        "dq_run",
        run_id,
        {"code": run_code, "rule": code, "status": status, "violations": len(violating)},
    )
    return {
        "code": run_code,
        "rule_code": code,
        "table": table,
        "ran_at": now,
        "checked": checked,
        "violations": len(violating),
        "status": status,
        "detail": detail,
    }


def run_all(db: Database, actor: str, as_of: str | None = None) -> list[Row]:
    """Run every active rule; each records its own outcome."""
    actor = require_actor(actor)
    return [
        run_rule(db, actor, str(rule["code"]), as_of)
        for rule in list_rules(db, status="active", limit=10000)
    ]
