"""Dataset catalogue for the report builder: the identifier allowlist.

This module is the security core of the data platform. A report
definition is user-supplied data, so nothing in it may ever become SQL
text. The rule that makes the runner safe is closed-world lookup:

* table names come only from :data:`DATASETS` values defined here;
* column names are accepted only when they are exact keys of a
  dataset's ``columns`` dict, and the SQL uses the catalogue's own key,
  never the caller's string;
* filter operators, aggregates and sort directions are accepted only as
  keys of the fixed dicts below, whose values are the SQL fragments;
* every value (filter operands, limits) is a bound parameter.

Anything else -- ``"x; DROP TABLE"``, a real column of another table, a
plausible-looking operator -- raises :class:`ValidationError` before any
SQL is built. Adding a reportable column is a code change here, reviewed
like any other; that friction is deliberate, because the catalogue is
also where we decide what is reportable at all (customer email, phone
and address are intentionally absent).
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from linenloop import validation as v
from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.report_datasets import DATASETS, Dataset

COLUMN_TYPES = ("number", "text", "date")

# Operator name -> SQL fragment. ``contains`` and ``in`` are expanded by
# the runner (escaped LIKE pattern / placeholder list); ``is_null`` and
# ``not_null`` take no operand. The fragments are the only operator text
# that can reach a query.
FILTER_OPS: dict[str, str] = {
    "eq": "=",
    "ne": "<>",
    "lt": "<",
    "le": "<=",
    "gt": ">",
    "ge": ">=",
    "contains": "LIKE",
    "in": "IN",
    "is_null": "IS NULL",
    "not_null": "IS NOT NULL",
}
NULL_OPS = ("is_null", "not_null")

# Aggregate name -> SQL function. ``count`` may target any catalogue
# column; the rest only number columns listed as measures, so averaging
# a status string is refused at definition time, not by SQLite.
AGGREGATES: dict[str, str] = {
    "count": "COUNT",
    "sum": "SUM",
    "avg": "AVG",
    "min": "MIN",
    "max": "MAX",
}

SORT_DIRS: dict[str, str] = {"asc": "ASC", "desc": "DESC"}

MAX_FILTERS = 20
MAX_GROUP_BY = 5
MAX_MEASURES = 10
MAX_SORT = 3
MAX_IN_VALUES = 100
DEFAULT_LIMIT = 500
MAX_LIMIT = 10000

_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def validate_dataset(key: object) -> Dataset:
    """The dataset named ``key``, or a validation error naming the set."""
    if not isinstance(key, str) or key not in DATASETS:
        allowed = ", ".join(sorted(DATASETS))
        raise ValidationError(f"dataset must be one of {allowed}: {key!r}")
    return DATASETS[key]


def validate_column(dataset: Dataset, name: object, field: str = "column") -> str:
    """Return the catalogue's own column name for ``name``.

    The returned string is the dict key from the catalogue, so even a
    caller string that happens to compare equal cannot smuggle its own
    bytes into SQL; anything not an exact key is refused outright.
    """
    if not isinstance(name, str) or name not in dataset.columns:
        allowed = ", ".join(dataset.columns)
        raise ValidationError(
            f"{field} is not a column of dataset {dataset.key} ({allowed}): {name!r}"
        )
    return next(key for key in dataset.columns if key == name)


def column_type(dataset: Dataset, name: str) -> str:
    return dataset.columns[validate_column(dataset, name)][0]


def validate_filter_op(op: object) -> str:
    if not isinstance(op, str) or op not in FILTER_OPS:
        allowed = ", ".join(FILTER_OPS)
        raise ValidationError(f"filter op must be one of {allowed}: {op!r}")
    return next(key for key in FILTER_OPS if key == op)


def validate_aggregate(agg: object) -> str:
    if not isinstance(agg, str) or agg not in AGGREGATES:
        allowed = ", ".join(AGGREGATES)
        raise ValidationError(f"aggregate must be one of {allowed}: {agg!r}")
    return next(key for key in AGGREGATES if key == agg)


def validate_sort_dir(direction: object) -> str:
    if not isinstance(direction, str) or direction not in SORT_DIRS:
        raise ValidationError(f"sort direction must be asc or desc: {direction!r}")
    return next(key for key in SORT_DIRS if key == direction)


def catalogue_listing(dataset_key: str | None = None) -> list[Row]:
    """The catalogue as JSON-able rows, for the CLI and report authors."""
    datasets = [validate_dataset(dataset_key)] if dataset_key else list(DATASETS.values())
    listing: list[Row] = []
    for ds in datasets:
        listing.append(
            {
                "dataset": ds.key,
                "table": ds.table,
                "label": ds.label,
                "columns": [
                    {
                        "name": name,
                        "type": kind,
                        "label": label,
                        "measure": name in ds.measures,
                        "dimension": name in ds.dimensions,
                    }
                    for name, (kind, label) in ds.columns.items()
                ],
                "measures": list(ds.measures),
                "dimensions": list(ds.dimensions),
                "default_sort": {"column": ds.default_sort[0], "dir": ds.default_sort[1]},
                "filter_ops": list(FILTER_OPS),
                "aggregates": list(AGGREGATES),
            }
        )
    return listing


def _check_value(kind: str, value: object, column: str) -> object:
    """Type-check one filter operand against its column type.

    Numbers are integers (money is cents, quantities are counts); a
    float or a numeric string is refused rather than coerced, so a
    definition means exactly what it says. Dates accept an ISO date or
    datetime and compare lexically, which is chronological for the
    ISO text the schema stores.
    """
    if kind == "number":
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValidationError(f"filter value for {column} must be an integer: {value!r}")
        return value
    if kind == "text":
        if not isinstance(value, str):
            raise ValidationError(f"filter value for {column} must be text: {value!r}")
        return value
    if not isinstance(value, str):
        raise ValidationError(f"filter value for {column} must be an ISO date: {value!r}")
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        pass
    try:
        return datetime.fromisoformat(value).isoformat(timespec="seconds")
    except ValueError:
        raise ValidationError(f"filter value for {column} must be an ISO date: {value!r}") from None


def _validate_filters(dataset: Dataset, raw: object) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_FILTERS:
        raise ValidationError(f"filters must be a list of at most {MAX_FILTERS} entries")
    filters: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict) or not set(entry) <= {"column", "op", "value"}:
            raise ValidationError(f"each filter needs column, op and value: {entry!r}")
        column = validate_column(dataset, entry.get("column"), "filter column")
        op = validate_filter_op(entry.get("op"))
        kind = dataset.columns[column][0]
        value = entry.get("value")
        if op in NULL_OPS:
            if value is not None:
                raise ValidationError(f"filter op {op} takes no value for {column}")
            filters.append({"column": column, "op": op, "value": None})
        elif op == "contains":
            if kind != "text":
                raise ValidationError(f"contains needs a text column, not {column} ({kind})")
            filters.append({"column": column, "op": op, "value": _check_value(kind, value, column)})
        elif op == "in":
            if not isinstance(value, list) or not 1 <= len(value) <= MAX_IN_VALUES:
                raise ValidationError(
                    f"in needs a list of 1 to {MAX_IN_VALUES} values for {column}"
                )
            filters.append(
                {
                    "column": column,
                    "op": op,
                    "value": [_check_value(kind, item, column) for item in value],
                }
            )
        else:
            if value is None:
                raise ValidationError(f"filter op {op} needs a value for {column}")
            filters.append({"column": column, "op": op, "value": _check_value(kind, value, column)})
    return filters


def _validate_group_by(dataset: Dataset, raw: object) -> list[str]:
    if not isinstance(raw, list) or len(raw) > MAX_GROUP_BY:
        raise ValidationError(f"group_by must be a list of at most {MAX_GROUP_BY} columns")
    group_by: list[str] = []
    for name in raw:
        column = validate_column(dataset, name, "group_by column")
        if column not in dataset.dimensions:
            allowed = ", ".join(dataset.dimensions) or "(none)"
            raise ValidationError(
                f"group_by column {column} is not a dimension of {dataset.key} ({allowed})"
            )
        if column in group_by:
            raise ValidationError(f"group_by names {column} twice")
        group_by.append(column)
    return group_by


def _validate_measures(dataset: Dataset, raw: object, group_by: list[str]) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_MEASURES:
        raise ValidationError(f"measures must be a list of at most {MAX_MEASURES} entries")
    measures: list[dict[str, Any]] = []
    aliases: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {"column", "agg", "alias"}:
            raise ValidationError(f"each measure needs column, agg and alias: {entry!r}")
        column = validate_column(dataset, entry.get("column"), "measure column")
        agg = validate_aggregate(entry.get("agg"))
        if agg != "count" and column not in dataset.measures:
            kind = dataset.columns[column][0]
            raise ValidationError(
                f"measure {agg} needs a measure column of {dataset.key}, not {column} ({kind})"
            )
        alias = entry.get("alias")
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            raise ValidationError(f"measure alias must be a lowercase identifier: {alias!r}")
        if alias in aliases or alias in group_by:
            raise ValidationError(f"measure alias {alias} collides with another output column")
        aliases.add(alias)
        measures.append({"column": column, "agg": agg, "alias": alias})
    return measures


def _validate_sort(
    dataset: Dataset, raw: object, group_by: list[str], measures: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    if not isinstance(raw, list) or len(raw) > MAX_SORT:
        raise ValidationError(f"sort must be a list of at most {MAX_SORT} entries")
    # In a grouped/aggregate report only output columns can be sorted
    # on; in a plain listing any catalogue column can. Sorting a grouped
    # report by a non-output column would be meaningless in SQLite's
    # bare-column semantics, so it is refused rather than guessed at.
    outputs = set(group_by) | {str(m["alias"]) for m in measures}
    sort: list[dict[str, Any]] = []
    for entry in raw:
        if not isinstance(entry, dict) or set(entry) != {"column", "dir"}:
            raise ValidationError(f"each sort entry needs column and dir: {entry!r}")
        name = entry.get("column")
        if outputs:
            if not isinstance(name, str) or name not in outputs:
                allowed = ", ".join(sorted(outputs))
                raise ValidationError(f"sort column must be an output column ({allowed}): {name!r}")
            column = next(key for key in outputs if key == name)
        else:
            column = validate_column(dataset, name, "sort column")
        if any(item["column"] == column for item in sort):
            raise ValidationError(f"sort names {column} twice")
        sort.append({"column": column, "dir": validate_sort_dir(entry.get("dir"))})
    return sort


def validate_definition(dataset_key: object, definition: object) -> dict[str, Any]:
    """Validate and normalise a report definition against the catalogue.

    Returns a fresh dict with every key present (``filters``,
    ``group_by``, ``measures``, ``sort``, ``limit``) so stored
    definitions and ad-hoc runs share one shape. Unknown keys are
    refused: a misspelled ``filter`` must fail loudly, not silently
    report over everything.
    """
    dataset = validate_dataset(dataset_key)
    if not isinstance(definition, dict):
        raise ValidationError(f"definition must be an object: {definition!r}")
    unknown = set(definition) - {"filters", "group_by", "measures", "sort", "limit"}
    if unknown:
        raise ValidationError(f"definition has unknown keys: {', '.join(sorted(unknown))}")
    filters = _validate_filters(dataset, definition.get("filters", []))
    group_by = _validate_group_by(dataset, definition.get("group_by", []))
    measures = _validate_measures(dataset, definition.get("measures", []), group_by)
    if group_by and not measures:
        raise ValidationError("group_by needs at least one measure to aggregate")
    sort = _validate_sort(dataset, definition.get("sort", []), group_by, measures)
    limit = definition.get("limit", DEFAULT_LIMIT)
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise ValidationError(f"limit must be an integer: {limit!r}")
    v.require_int(limit, "limit", 1, MAX_LIMIT)
    return {
        "filters": filters,
        "group_by": group_by,
        "measures": measures,
        "sort": sort,
        "limit": limit,
    }


def output_columns(dataset: Dataset, definition: dict[str, Any]) -> list[str]:
    """Output column names in order for a validated definition."""
    group_by: list[str] = definition["group_by"]
    measures: list[dict[str, Any]] = definition["measures"]
    if group_by or measures:
        return [*group_by, *(str(m["alias"]) for m in measures)]
    return list(dataset.columns)
