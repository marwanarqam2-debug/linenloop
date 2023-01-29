"""Execute report definitions: allowlisted SQL, bound values only.

The runner is where the catalogue's promise is kept. Every identifier
in the generated SQL -- table, columns, aggregate functions, operators,
sort directions, measure aliases -- is taken from
:mod:`linenloop.report_catalog` constants or from a definition that
``validate_definition`` has just re-checked against them; the caller's
own strings are never interpolated. Filter operands and the limit are
bound parameters, ``IN`` lists become one placeholder per value (capped
by the catalogue), and ``contains`` escapes LIKE wildcards so a ``%``
in a search term matches a literal percent, not everything.

Three shapes run: a plain listing (no group_by, no measures) selects
the catalogue columns; measures alone aggregate to one row; group_by
plus measures aggregates per group. A separate totals query over the
same filters gives grand totals for the measures, and fetching
``limit + 1`` rows makes truncation a fact, not a guess.
"""

from __future__ import annotations

import time
from typing import Any

from linenloop.db import Database, Row
from linenloop.errors import StateError
from linenloop.report_builder import get_report_definition
from linenloop.report_catalog import (
    AGGREGATES,
    FILTER_OPS,
    NULL_OPS,
    SORT_DIRS,
    output_columns,
    validate_dataset,
    validate_definition,
)
from linenloop.report_datasets import Dataset


def _quote(identifier: str) -> str:
    """Double-quote an allowlisted identifier.

    The identifier has already been proven to be a catalogue key or a
    regex-validated alias; quoting is defence in depth so that even a
    future catalogue column colliding with a SQL keyword stays safe.
    """
    return '"' + identifier.replace('"', '""') + '"'


def _where(definition: dict[str, Any]) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for entry in definition["filters"]:
        column = _quote(str(entry["column"]))
        op = str(entry["op"])
        fragment = FILTER_OPS[op]
        if op in NULL_OPS:
            clauses.append(f"{column} {fragment}")
        elif op == "contains":
            # Escape the escape character first, then the wildcards, so
            # the operand is matched literally inside the %...% frame.
            term = str(entry["value"]).replace("\\", "\\\\").replace("%", "\\%")
            term = term.replace("_", "\\_")
            clauses.append(f"{column} LIKE ? ESCAPE '\\'")
            params.append(f"%{term}%")
        elif op == "in":
            values: list[Any] = entry["value"]
            placeholders = ", ".join("?" for _ in values)
            clauses.append(f"{column} IN ({placeholders})")
            params.extend(values)
        else:
            clauses.append(f"{column} {fragment} ?")
            params.append(entry["value"])
    return (" WHERE " + " AND ".join(clauses) if clauses else ""), params


def _measure_expr(measure: dict[str, Any]) -> str:
    function = AGGREGATES[str(measure["agg"])]
    column = _quote(str(measure["column"]))
    return f"{function}({column}) AS {_quote(str(measure['alias']))}"


def _select_list(dataset: Dataset, definition: dict[str, Any]) -> str:
    group_by: list[str] = definition["group_by"]
    measures: list[dict[str, Any]] = definition["measures"]
    if group_by or measures:
        parts = [_quote(column) for column in group_by]
        parts.extend(_measure_expr(measure) for measure in measures)
        return ", ".join(parts)
    return ", ".join(_quote(column) for column in dataset.columns)


def _order_by(dataset: Dataset, definition: dict[str, Any]) -> str:
    sort: list[dict[str, Any]] = definition["sort"]
    group_by: list[str] = definition["group_by"]
    measures: list[dict[str, Any]] = definition["measures"]
    if sort:
        terms = [f"{_quote(str(entry['column']))} {SORT_DIRS[str(entry['dir'])]}" for entry in sort]
        # A deterministic tiebreak keeps paged/truncated output stable
        # between runs of the same definition over unchanged data.
        tiebreak = group_by[0] if group_by else dataset.default_sort[0]
        if not measures and all(entry["column"] != tiebreak for entry in sort):
            terms.append(f"{_quote(tiebreak)} ASC")
        return " ORDER BY " + ", ".join(terms)
    if group_by:
        return " ORDER BY " + ", ".join(f"{_quote(column)} ASC" for column in group_by)
    if measures:
        return ""
    column, direction = dataset.default_sort
    return f" ORDER BY {_quote(column)} {SORT_DIRS[direction]}"


def build_query(
    dataset_key: str, definition: dict[str, Any]
) -> tuple[str, tuple[Any, ...], dict[str, Any]]:
    """The SQL, bound parameters and normalised definition for a run.

    Exposed for tests and debugging: the statement can be inspected to
    prove no caller text reached it, without executing anything.
    """
    dataset = validate_dataset(dataset_key)
    normalised = validate_definition(dataset.key, definition)
    where, params = _where(normalised)
    group_by: list[str] = normalised["group_by"]
    group_clause = (
        " GROUP BY " + ", ".join(_quote(column) for column in group_by) if group_by else ""
    )
    sql = (
        f"SELECT {_select_list(dataset, normalised)} FROM {_quote(dataset.table)}"  # noqa: S608
        f"{where}{group_clause}{_order_by(dataset, normalised)} LIMIT ?"
    )
    return sql, (*params, int(normalised["limit"]) + 1), normalised


def _totals(
    db: Database, dataset: Dataset, normalised: dict[str, Any], where: str, params: list[Any]
) -> dict[str, Any]:
    measures: list[dict[str, Any]] = normalised["measures"]
    if not measures:
        return {}
    select = ", ".join(_measure_expr(measure) for measure in measures)
    row = db.query_one(
        f"SELECT {select} FROM {_quote(dataset.table)}{where}",  # noqa: S608
        tuple(params),
    )
    if row is None:  # pragma: no cover - aggregate without GROUP BY always returns a row
        return {str(m["alias"]): None for m in measures}
    return {str(m["alias"]): _clean_value(m, row[str(m["alias"])]) for m in measures}


def _clean_value(measure: dict[str, Any], value: Any) -> Any:
    """Normalise one aggregate result for JSON consumers.

    ``avg`` is the one non-integer a report can produce; it is rounded
    to three decimals (milli precision, matching the rest of the
    system) instead of leaking a long binary float. Counts and sums of
    integer columns stay integers; an aggregate over no rows stays
    ``None`` rather than pretending to be zero.
    """
    if value is None:
        return None
    if measure["agg"] == "avg":
        return round(float(value), 3)
    return int(value)


def _clean_rows(rows: list[Row], normalised: dict[str, Any]) -> list[Row]:
    measures: list[dict[str, Any]] = normalised["measures"]
    for row in rows:
        for measure in measures:
            alias = str(measure["alias"])
            row[alias] = _clean_value(measure, row[alias])
    return rows


def run_definition(db: Database, dataset_key: str, definition: dict[str, Any]) -> Row:
    """Run an ad-hoc definition without saving it.

    Returns ``{dataset, columns, rows, totals, row_count, truncated,
    limit, duration_ms, definition}`` -- everything the output
    renderers and the schedule recorder need, all JSON-able.
    """
    dataset = validate_dataset(dataset_key)
    sql, params, normalised = build_query(dataset.key, definition)
    where, where_params = _where(normalised)
    started = time.perf_counter()
    fetched = db.query(sql, params)
    totals = _totals(db, dataset, normalised, where, where_params)
    duration_ms = round((time.perf_counter() - started) * 1000)
    limit = int(normalised["limit"])
    truncated = len(fetched) > limit
    rows = _clean_rows(fetched[:limit], normalised)
    return {
        "dataset": dataset.key,
        "columns": output_columns(dataset, normalised),
        "rows": rows,
        "totals": totals,
        "row_count": len(rows),
        "truncated": truncated,
        "limit": limit,
        "duration_ms": duration_ms,
        "definition": normalised,
    }


def run_report(db: Database, code: str) -> Row:
    """Run a saved definition by code; retired definitions do not run.

    Refusing retired reports (rather than running them quietly) is
    what makes retire a real stop for schedules and ad-hoc use alike;
    clone the definition to revive it under a new code.
    """
    saved = get_report_definition(db, code)
    if saved["status"] == "retired":
        raise StateError(f"report definition {code} is retired and cannot run")
    result = run_definition(db, str(saved["dataset"]), saved["definition"])
    result["code"] = saved["code"]
    result["name"] = saved["name"]
    result["version"] = saved["version"]
    return result
