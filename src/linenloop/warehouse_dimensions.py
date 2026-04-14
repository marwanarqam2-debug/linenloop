"""BI semantic dimensions: the governed ways to slice a dataset.

A dimension names one catalogue dimension column of one dataset
-- customer kind, item category, invoice status -- with a
hierarchy level, so every dashboard slices revenue the same way
instead of each analyst inventing a grouping. One dimension per
dataset column: two names for one slice is how governed layers
rot. Metrics link to dimensions of their own dataset only, and a
retired dimension refuses new links while existing links keep
their history readable.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)
from linenloop.warehouse_common import (
    dataset_or_refuse,
    insert_child_row,
    party_code,
    require_count,
    stamp,
)

DIMENSION_STATUSES = ("active", "retired")
_DIMENSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
_DIMENSION_SELECT = "SELECT x.* FROM warehouse_dimensions x"


@mutation
def add_dimension(
    db: Database,
    actor: str,
    code: str,
    name: str,
    dataset: str,
    column_name: str,
    owner: str,
    hierarchy_level: int = 1,
) -> Row:
    code = v.require_code(code, "dimension code")
    ds = dataset_or_refuse(dataset)
    column = column_name.strip()
    if column not in ds.dimensions:
        raise ValidationError(
            f"dimension column must be a {ds.key} dimension"
            f" ({', '.join(ds.dimensions) or 'none'}): {column_name!r}"
        )
    clash = db.query_one(
        "SELECT code FROM warehouse_dimensions WHERE dataset = ? AND column_name = ?",
        (ds.key, column),
    )
    if clash:
        raise ConflictError(f"dimension {clash['code']} already governs {ds.key}.{column}")
    create_coded(
        db,
        actor,
        "warehouse_dimensions",
        "warehouse_dimension",
        "dimension",
        {
            "code": code,
            "name": v.require_text(name, "dimension name"),
            "dataset": ds.key,
            "column_name": column,
            "hierarchy_level": require_count(hierarchy_level, "hierarchy level", 1, 5),
            "owner": party_code(owner, "owner code"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_dimension(db, code)


def get_dimension(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _DIMENSION_SELECT, code, "dimension")


def list_dimensions(
    db: Database,
    dataset: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DIMENSION_STATUSES)
    ds_key = dataset_or_refuse(dataset).key if dataset else None
    return list_select(
        db,
        _DIMENSION_SELECT,
        "x.code",
        limit,
        ("x.dataset", ds_key),
        ("x.status", cleaned),
    )


@mutation
def set_dimension_status(db: Database, actor: str, code: str, status: str) -> Row:
    dimension = get_dimension(db, code)
    move_status(
        db,
        actor,
        "warehouse_dimensions",
        "warehouse_dimension",
        "dimension",
        dimension,
        status,
        _DIMENSION_TRANSITIONS,
    )
    return get_dimension(db, code)


@mutation
def link_metric_dimension(db: Database, actor: str, metric_code: str, dimension_code: str) -> Row:
    """Allow one metric to be sliced by one dimension of its dataset."""
    from linenloop.warehouse_metrics import get_metric, metric_detail

    metric = get_metric(db, metric_code)
    dimension = get_dimension(db, dimension_code)
    if metric["status"] == "deprecated":
        raise StateError(f"metric {metric_code} is deprecated; it takes no new dimensions")
    if dimension["status"] != "active":
        raise StateError(f"dimension {dimension_code} is retired; it cannot be linked")
    if dimension["dataset"] != metric["dataset"]:
        raise ConflictError(
            f"dimension {dimension_code} slices {dimension['dataset']}"
            f" but metric {metric_code} measures {metric['dataset']}"
        )
    clash = db.query_one(
        "SELECT id FROM warehouse_metric_dimensions WHERE metric_id = ? AND dimension_id = ?",
        (metric["id"], dimension["id"]),
    )
    if clash:
        raise ConflictError(f"metric {metric_code} is already sliceable by {dimension_code}")
    insert_child_row(
        db,
        "warehouse_metric_dimensions",
        {"metric_id": int(metric["id"]), "dimension_id": int(dimension["id"])},
    )
    audit_row(
        db,
        actor,
        "warehouse_metric.dimension_link",
        "warehouse_metric",
        int(metric["id"]),
        {"code": metric_code, "dimension": dimension_code},
    )
    return metric_detail(db, metric_code)
