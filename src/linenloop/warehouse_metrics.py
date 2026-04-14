"""BI semantic metrics: governed formulas over allowlisted measures.

A metric is a named formula -- sum, count, average, minimum,
maximum, or a ratio of two measures in basis points -- over one
catalogue dataset, ranging only over that dataset's allowlisted
measures, so a definition can never aggregate a column the
catalogue kept out of reporting. Drafts are editable (each edit
bumps ``version``); certification is a second-person act that
freezes the definition consumers trust, and deprecation is the
soft stop that refuses new usage while history stays readable.
Evaluation aggregates in SQL over allowlisted identifiers;
averages land in milli-units, ratios in basis points, exact.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)
from linenloop.warehouse_common import (
    dataset_or_refuse,
    party_code,
    ratio_bps,
    round_div,
    stamp,
)

FORMULA_KINDS = ("sum", "count", "average", "min", "max", "ratio_bps")
METRIC_STATUSES = ("draft", "certified", "deprecated")
_METRIC_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("certified", "deprecated"),
    "certified": ("deprecated",),
    "deprecated": (),
}
_METRIC_SELECT = "SELECT x.* FROM warehouse_metrics x"


def _validate_formula(
    dataset: str, formula_kind: str, measure: str, denominator: str
) -> tuple[str, str, str, str]:
    ds = dataset_or_refuse(dataset)
    kind = v.require_choice(formula_kind, FORMULA_KINDS, "formula kind")
    measure = measure.strip()
    denominator = denominator.strip()
    if kind == "count":
        if measure or denominator:
            raise ValidationError("a count metric names no measure")
    else:
        if measure not in ds.measures:
            raise ValidationError(
                f"measure must be a {ds.key} measure"
                f" ({', '.join(ds.measures) or 'none'}): {measure!r}"
            )
        if kind == "ratio_bps":
            if denominator not in ds.measures:
                raise ValidationError(
                    f"denominator measure must be a {ds.key} measure"
                    f" ({', '.join(ds.measures)}): {denominator!r}"
                )
            if denominator == measure:
                raise ValidationError("a ratio metric needs two different measures")
        elif denominator:
            raise ValidationError(f"a {kind} metric names no denominator measure")
    return ds.key, kind, measure, denominator


@mutation
def add_metric(
    db: Database,
    actor: str,
    code: str,
    name: str,
    dataset: str,
    formula_kind: str,
    owner: str,
    description: str,
    measure: str = "",
    denominator_measure: str = "",
    unit: str = "count",
) -> Row:
    code = v.require_code(code, "metric code")
    ds_key, kind, measure, denominator = _validate_formula(
        dataset, formula_kind, measure, denominator_measure
    )
    create_coded(
        db,
        actor,
        "warehouse_metrics",
        "warehouse_metric",
        "metric",
        {
            "code": code,
            "name": v.require_text(name, "metric name"),
            "dataset": ds_key,
            "formula_kind": kind,
            "measure": measure,
            "denominator_measure": denominator,
            "unit": v.require_text(unit, "metric unit", 50),
            "owner": party_code(owner, "owner code"),
            "description": v.require_text(description, "metric description", 1000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_metric(db, code)


def get_metric(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _METRIC_SELECT, code, "metric")


def metric_detail(db: Database, code: str) -> Row:
    """One metric with its linked dimensions and lifetime usage."""
    metric = get_metric(db, code)
    metric["dimensions"] = db.query(
        "SELECT d.code, d.name, d.column_name, d.hierarchy_level, d.status"
        " FROM warehouse_metric_dimensions md"
        " JOIN warehouse_dimensions d ON d.id = md.dimension_id"
        " WHERE md.metric_id = ? ORDER BY d.hierarchy_level, d.code",
        (metric["id"],),
    )
    usage = db.query_one(
        "SELECT COALESCE(SUM(query_count), 0) AS queries,"
        " COUNT(DISTINCT consumer) AS consumers, MAX(used_on) AS last_used_on"
        " FROM warehouse_metric_usage WHERE metric_id = ?",
        (metric["id"],),
    )
    metric["usage_queries"] = int(usage["queries"]) if usage else 0
    metric["usage_consumers"] = int(usage["consumers"]) if usage else 0
    metric["last_used_on"] = str(usage["last_used_on"] or "") if usage else ""
    return metric


def list_metrics(
    db: Database,
    dataset: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, METRIC_STATUSES)
    ds_key = dataset_or_refuse(dataset).key if dataset else None
    return list_select(
        db,
        _METRIC_SELECT,
        "x.code",
        limit,
        ("x.dataset", ds_key),
        ("x.status", cleaned),
    )


@mutation
def update_metric(
    db: Database,
    actor: str,
    code: str,
    formula_kind: str | None = None,
    measure: str | None = None,
    denominator_measure: str | None = None,
    unit: str | None = None,
    description: str | None = None,
) -> Row:
    """Edit a draft metric; certified definitions are frozen."""
    metric = get_metric(db, code)
    if metric["status"] != "draft":
        raise StateError(f"metric {code} is {metric['status']}; only a draft metric is editable")
    _, kind, measure, denominator = _validate_formula(
        str(metric["dataset"]),
        formula_kind if formula_kind is not None else str(metric["formula_kind"]),
        measure if measure is not None else str(metric["measure"]),
        denominator_measure
        if denominator_measure is not None
        else str(metric["denominator_measure"]),
    )
    db.execute(
        "UPDATE warehouse_metrics SET formula_kind = ?, measure = ?,"
        " denominator_measure = ?, unit = ?, description = ?, version = version + 1"
        " WHERE id = ?",
        (
            kind,
            measure,
            denominator,
            v.require_text(unit, "metric unit", 50) if unit is not None else metric["unit"],
            v.require_text(description, "metric description", 1000)
            if description is not None
            else metric["description"],
            metric["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "warehouse_metric.update",
        "warehouse_metric",
        int(metric["id"]),
        {"code": code, "version": int(metric["version"]) + 1},
    )
    return get_metric(db, code)


@mutation
def set_metric_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Certify (second person, dated) or deprecate a metric."""
    metric = get_metric(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "certified":
        require_second_person(actor, str(metric["created_by"]), f"certifying metric {code}")
        if not on:
            raise ValidationError("certifying a metric needs an --on date")
        extra = {
            "certified_by": actor,
            "certified_on": v.parse_date(on, "certified on").isoformat(),
        }
    move_status(
        db,
        actor,
        "warehouse_metrics",
        "warehouse_metric",
        "metric",
        metric,
        status,
        _METRIC_TRANSITIONS,
        extra=extra,
    )
    return get_metric(db, code)


def evaluate_metric(db: Database, code: str, dimension_code: str = "") -> list[Row]:
    """Evaluate a metric in total, or grouped by a linked dimension.

    Rows carry exact numerator/denominator beside the rounded
    value. Deprecated refuses; draft evaluates as a preview.
    """
    metric = get_metric(db, code)
    if metric["status"] == "deprecated":
        raise StateError(f"metric {code} is deprecated; it no longer evaluates")
    ds = dataset_or_refuse(str(metric["dataset"]))
    group_column = ""
    if dimension_code:
        linked = db.query_one(
            "SELECT d.column_name, d.dataset FROM warehouse_metric_dimensions md"
            " JOIN warehouse_dimensions d ON d.id = md.dimension_id"
            " WHERE md.metric_id = ? AND d.code = ?",
            (metric["id"], dimension_code),
        )
        if linked is None:
            raise StateError(
                f"metric {code} is not sliceable by dimension {dimension_code}; link it first"
            )
        group_column = str(linked["column_name"])
    measure = str(metric["measure"])
    denominator = str(metric["denominator_measure"])
    aggregates = ["COUNT(*) AS n"]
    if measure:
        aggregates += [
            f"COALESCE(SUM({measure}), 0) AS total",
            f"MIN({measure}) AS lo",
            f"MAX({measure}) AS hi",
        ]
    if denominator:
        aggregates.append(f"COALESCE(SUM({denominator}), 0) AS denom_total")
    if group_column:
        sql = (
            f"SELECT {group_column} AS group_value, {', '.join(aggregates)}"  # noqa: S608
            f" FROM {ds.table} GROUP BY {group_column} ORDER BY {group_column}"
        )
    else:
        sql = f"SELECT {', '.join(aggregates)} FROM {ds.table}"  # noqa: S608
    kind = str(metric["formula_kind"])
    rows: list[Row] = []
    for row in db.query(sql):
        n = int(row["n"])
        total = int(row["total"]) if measure else 0
        denom_total = int(row["denom_total"]) if denominator else 0
        if kind == "count":
            numerator, denom, value = n, 1, n
        elif kind == "sum":
            numerator, denom, value = total, 1, total
        elif kind == "average":
            numerator, denom = total, n
            value = round_div(total * 1000, n) if n else 0
        elif kind == "min":
            numerator = denom = 1
            value = int(row["lo"]) if row["lo"] is not None else 0
            numerator = value
        elif kind == "max":
            numerator = denom = 1
            value = int(row["hi"]) if row["hi"] is not None else 0
            numerator = value
        else:  # ratio_bps
            numerator, denom, value = total, denom_total, ratio_bps(total, denom_total)
        rows.append(
            {
                "metric_code": code,
                "group_value": str(row["group_value"]) if group_column else "",
                "row_count": n,
                "numerator": numerator,
                "denominator": denom,
                "value": value,
                "unit": "milli"
                if kind == "average"
                else "bps"
                if kind == "ratio_bps"
                else str(metric["unit"]),
                "certified": metric["status"] == "certified",
            }
        )
    return rows
