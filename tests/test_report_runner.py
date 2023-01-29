"""Report runner: grouping, filters, totals, truncation, injection."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import report_builder as rb
from linenloop import report_runner as rr
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.items import add_item


@pytest.fixture()
def seeded(db: Database) -> Database:
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel", credit_limit_cents=100000)
    add_customer(db, ACTOR, "HTL-02", "Airport Hotel", "hotel", credit_limit_cents=50000)
    add_customer(db, ACTOR, "HSP-01", "City Clinic", "hospital", credit_limit_cents=30000)
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    add_item(db, ACTOR, "TWL-B", "Bath towel", "towel", 95, 1200)
    return db


def test_grouped_measures_and_totals(seeded: Database) -> None:
    result = rr.run_definition(
        seeded,
        "customers",
        {
            "group_by": ["kind"],
            "measures": [
                {"column": "id", "agg": "count", "alias": "customers"},
                {"column": "credit_limit_cents", "agg": "sum", "alias": "credit"},
                {"column": "credit_limit_cents", "agg": "avg", "alias": "avg_credit"},
            ],
        },
    )
    assert result["columns"] == ["kind", "customers", "credit", "avg_credit"]
    assert result["rows"] == [
        {"kind": "hospital", "customers": 1, "credit": 30000, "avg_credit": 30000.0},
        {"kind": "hotel", "customers": 2, "credit": 150000, "avg_credit": 75000.0},
    ]
    assert result["totals"] == {"customers": 3, "credit": 180000, "avg_credit": 60000.0}
    assert result["row_count"] == 2
    assert result["truncated"] is False
    assert result["duration_ms"] >= 0
    assert result["dataset"] == "customers"


def test_plain_listing_filters_and_sort(seeded: Database) -> None:
    result = rr.run_definition(
        seeded,
        "customers",
        {
            "filters": [
                {"column": "kind", "op": "eq", "value": "hotel"},
                {"column": "credit_limit_cents", "op": "gt", "value": 40000},
            ],
            "sort": [{"column": "credit_limit_cents", "dir": "asc"}],
        },
    )
    assert [row["code"] for row in result["rows"]] == ["HTL-02", "HTL-01"]
    assert result["totals"] == {}
    assert result["columns"][0] == "id"
    contains = rr.run_definition(
        seeded,
        "customers",
        {"filters": [{"column": "name", "op": "contains", "value": "Hotel"}]},
    )
    assert [row["code"] for row in contains["rows"]] == ["HTL-01", "HTL-02"]
    in_result = rr.run_definition(
        seeded,
        "items",
        {"filters": [{"column": "code", "op": "in", "value": ["TWL-B", "NOPE"]}]},
    )
    assert [row["code"] for row in in_result["rows"]] == ["TWL-B"]
    nulls = rr.run_definition(
        seeded,
        "contracts",
        {"filters": [{"column": "ends_on", "op": "is_null"}]},
    )
    assert nulls["rows"] == []


def test_measures_only_and_empty_aggregate(seeded: Database) -> None:
    result = rr.run_definition(
        seeded,
        "items",
        {
            "measures": [
                {"column": "rental_cents", "agg": "min", "alias": "cheapest"},
                {"column": "rental_cents", "agg": "max", "alias": "dearest"},
            ]
        },
    )
    assert result["rows"] == [{"cheapest": 95, "dearest": 185}]
    assert result["totals"] == {"cheapest": 95, "dearest": 185}
    empty = rr.run_definition(
        seeded,
        "items",
        {
            "filters": [{"column": "category", "op": "eq", "value": "gown"}],
            "measures": [{"column": "rental_cents", "agg": "sum", "alias": "total"}],
        },
    )
    # SUM over no rows is NULL, reported as None rather than a fake 0.
    assert empty["rows"] == [{"total": None}]
    assert empty["totals"] == {"total": None}


def test_truncation_is_detected_not_guessed(seeded: Database) -> None:
    result = rr.run_definition(seeded, "customers", {"limit": 2})
    assert result["row_count"] == 2
    assert result["truncated"] is True
    assert [row["code"] for row in result["rows"]] == ["HSP-01", "HTL-01"]
    exact = rr.run_definition(seeded, "customers", {"limit": 3})
    assert exact["truncated"] is False


def test_injection_attempts_are_refused_or_bound(seeded: Database) -> None:
    with pytest.raises(ValidationError, match="is not a column"):
        rr.run_definition(
            seeded,
            "customers",
            {"filters": [{"column": "x; DROP TABLE customers", "op": "eq", "value": 1}]},
        )
    with pytest.raises(ValidationError, match="filter op"):
        rr.run_definition(
            seeded,
            "customers",
            {"filters": [{"column": "code", "op": "= 'x' OR 1=1 --", "value": "x"}]},
        )
    # A hostile value is just a value: bound, matched literally, no rows.
    result = rr.run_definition(
        seeded,
        "customers",
        {"filters": [{"column": "name", "op": "eq", "value": "x' OR 1=1 --"}]},
    )
    assert result["rows"] == []
    # LIKE wildcards in a contains term are escaped, not patterns.
    add_customer(seeded, ACTOR, "PCT-01", "100% Linen", "hotel")
    wild = rr.run_definition(
        seeded,
        "customers",
        {"filters": [{"column": "name", "op": "contains", "value": "%"}]},
    )
    assert [row["code"] for row in wild["rows"]] == ["PCT-01"]
    underscore = rr.run_definition(
        seeded,
        "customers",
        {"filters": [{"column": "code", "op": "contains", "value": "_"}]},
    )
    assert underscore["rows"] == []
    # The table is still there and complete.
    assert rr.run_definition(seeded, "customers", {})["row_count"] == 4


def test_build_query_contains_no_caller_text(seeded: Database) -> None:
    sql, params, _normalised = rr.build_query(
        "customers",
        {
            "filters": [
                {"column": "name", "op": "contains", "value": "Harbour; DROP TABLE"},
                {"column": "kind", "op": "in", "value": ["hotel", "hospital"]},
            ],
            "limit": 10,
        },
    )
    assert "Harbour" not in sql
    assert "DROP" not in sql
    assert sql.count("?") == 4  # contains + two IN values + limit
    assert params[-1] == 11  # limit + 1 for truncation detection


def test_run_saved_report_and_retired_refusal(seeded: Database) -> None:
    rb.create_report_definition(
        seeded,
        ACTOR,
        "BY-KIND",
        "By kind",
        "customers",
        {
            "group_by": ["kind"],
            "measures": [{"column": "id", "agg": "count", "alias": "n"}],
            "sort": [{"column": "n", "dir": "desc"}],
        },
    )
    result = rr.run_report(seeded, "BY-KIND")
    assert result["code"] == "BY-KIND"
    assert result["version"] == 1
    assert result["rows"] == [
        {"kind": "hotel", "n": 2},
        {"kind": "hospital", "n": 1},
    ]
    rb.retire_report_definition(seeded, ACTOR, "BY-KIND")
    with pytest.raises(StateError, match="retired and cannot run"):
        rr.run_report(seeded, "BY-KIND")
