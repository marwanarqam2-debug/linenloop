"""Dataset catalogue: allowlists refuse everything not listed."""

from __future__ import annotations

import pytest

from linenloop import report_catalog as rc
from linenloop.errors import ValidationError


def test_catalogue_covers_core_datasets() -> None:
    assert set(rc.DATASETS) == {
        "customers",
        "items",
        "contracts",
        "deliveries",
        "delivery_lines",
        "invoices",
        "charges",
        "stock",
        "wash_batches",
        "pieces",
        "purchase_orders",
        "cases",
        "audit",
    }
    assert rc.DATASETS["stock"].table == "stock_balances"
    assert rc.DATASETS["audit"].table == "audit_log"
    # Contact details are deliberately not reportable.
    assert "email" not in rc.DATASETS["customers"].columns
    assert "phone" not in rc.DATASETS["customers"].columns


def test_every_dataset_is_internally_consistent() -> None:
    for dataset in rc.DATASETS.values():
        for name, (kind, label) in dataset.columns.items():
            assert kind in rc.COLUMN_TYPES
            assert label
            assert name.isidentifier()
        for measure in dataset.measures:
            assert dataset.columns[measure][0] == "number"
        for dimension in dataset.dimensions:
            assert dimension in dataset.columns
        column, direction = dataset.default_sort
        assert column in dataset.columns
        assert direction in rc.SORT_DIRS


def test_catalogue_listing_shape() -> None:
    listing = rc.catalogue_listing("customers")
    assert len(listing) == 1
    entry = listing[0]
    assert entry["dataset"] == "customers"
    assert entry["table"] == "customers"
    assert entry["measures"] == ["credit_limit_cents", "payment_terms_days"]
    assert entry["dimensions"] == ["kind", "status"]
    assert entry["default_sort"] == {"column": "code", "dir": "asc"}
    by_name = {column["name"]: column for column in entry["columns"]}
    assert by_name["credit_limit_cents"]["measure"] is True
    assert by_name["kind"]["dimension"] is True
    assert by_name["code"]["type"] == "text"
    assert len(rc.catalogue_listing()) == len(rc.DATASETS)
    with pytest.raises(ValidationError, match="dataset must be one of"):
        rc.catalogue_listing("customers; DROP TABLE customers")


@pytest.mark.parametrize(
    "bad",
    ["x; DROP TABLE customers", "code OR 1=1", "email", "CODE", " code", "", "code--"],
)
def test_validate_column_refuses_injection_and_foreign_columns(bad: str) -> None:
    dataset = rc.validate_dataset("customers")
    with pytest.raises(ValidationError, match="is not a column"):
        rc.validate_column(dataset, bad)


def test_validate_op_aggregate_direction_allowlists() -> None:
    assert rc.validate_filter_op("contains") == "contains"
    assert rc.validate_aggregate("sum") == "sum"
    assert rc.validate_sort_dir("desc") == "desc"
    for bad in ("like", "=; DROP", "regexp", ""):
        with pytest.raises(ValidationError, match="filter op"):
            rc.validate_filter_op(bad)
    for bad in ("median", "sum(total_cents)", "count(*)"):
        with pytest.raises(ValidationError, match="aggregate"):
            rc.validate_aggregate(bad)
    with pytest.raises(ValidationError, match="sort direction"):
        rc.validate_sort_dir("desc; DROP TABLE customers")


def test_validate_definition_normalises_defaults() -> None:
    normalised = rc.validate_definition("items", {})
    assert normalised == {
        "filters": [],
        "group_by": [],
        "measures": [],
        "sort": [],
        "limit": 500,
    }
    normalised = rc.validate_definition(
        "invoices",
        {
            "filters": [{"column": "status", "op": "in", "value": ["issued", "paid"]}],
            "group_by": ["status"],
            "measures": [{"column": "total_cents", "agg": "sum", "alias": "total"}],
            "sort": [{"column": "total", "dir": "desc"}],
            "limit": 25,
        },
    )
    assert normalised["limit"] == 25
    assert normalised["filters"][0]["value"] == ["issued", "paid"]


@pytest.mark.parametrize(
    "definition",
    [
        {"filter": []},
        {"filters": [{"column": "code", "op": "eq"}]},
        {"filters": [{"column": "code", "op": "eq", "value": None}]},
        {"filters": [{"column": "code", "op": "is_null", "value": "x"}]},
        {"filters": [{"column": "credit_limit_cents", "op": "contains", "value": "1"}]},
        {"filters": [{"column": "credit_limit_cents", "op": "eq", "value": "100"}]},
        {"filters": [{"column": "credit_limit_cents", "op": "eq", "value": 1.5}]},
        {"filters": [{"column": "credit_limit_cents", "op": "eq", "value": True}]},
        {"filters": [{"column": "created_at", "op": "ge", "value": "yesterday"}]},
        {"filters": [{"column": "status", "op": "in", "value": []}]},
        {"filters": [{"column": "status", "op": "in", "value": "active"}]},
        {"group_by": ["name"], "measures": [{"column": "id", "agg": "count", "alias": "n"}]},
        {
            "group_by": ["kind", "kind"],
            "measures": [{"column": "id", "agg": "count", "alias": "n"}],
        },
        {"group_by": ["kind"]},
        {"measures": [{"column": "name", "agg": "sum", "alias": "x"}]},
        {"measures": [{"column": "kind", "agg": "avg", "alias": "x"}]},
        {"measures": [{"column": "credit_limit_cents", "agg": "sum", "alias": "Bad Alias"}]},
        {"measures": [{"column": "credit_limit_cents", "agg": "sum", "alias": "x;drop"}]},
        {"group_by": ["kind"], "measures": [{"column": "id", "agg": "count", "alias": "kind"}]},
        {
            "measures": [
                {"column": "id", "agg": "count", "alias": "n"},
                {"column": "id", "agg": "count", "alias": "n"},
            ]
        },
        {"sort": [{"column": "x; DROP TABLE", "dir": "asc"}]},
        {
            "group_by": ["kind"],
            "measures": [{"column": "id", "agg": "count", "alias": "n"}],
            "sort": [{"column": "name", "dir": "asc"}],
        },
        {"limit": 0},
        {"limit": 10001},
        {"limit": "10"},
    ],
)
def test_validate_definition_refuses_bad_shapes(definition: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        rc.validate_definition("customers", definition)


def test_validate_definition_caps() -> None:
    too_many = [{"column": "status", "op": "eq", "value": "active"}] * 21
    with pytest.raises(ValidationError, match="at most 20"):
        rc.validate_definition("customers", {"filters": too_many})
    big_in = [{"column": "status", "op": "in", "value": ["active"] * 101}]
    with pytest.raises(ValidationError, match="1 to 100"):
        rc.validate_definition("customers", {"filters": big_in})


def test_output_columns_order() -> None:
    dataset = rc.validate_dataset("customers")
    listing = rc.validate_definition("customers", {})
    assert rc.output_columns(dataset, listing) == list(dataset.columns)
    grouped = rc.validate_definition(
        "customers",
        {
            "group_by": ["kind", "status"],
            "measures": [{"column": "id", "agg": "count", "alias": "n"}],
        },
    )
    assert rc.output_columns(dataset, grouped) == ["kind", "status", "n"]
