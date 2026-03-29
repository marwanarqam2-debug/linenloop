"""Semantic layer: formulas, certification, slicing, usage."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item
from linenloop import warehouse_dimensions, warehouse_metrics, warehouse_usage
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from warehouse_seed import SECOND, warehouse_world


def test_evaluate_sum_total_and_grouped(db: Database) -> None:
    warehouse_world(db)
    total = warehouse_metrics.evaluate_metric(db, "MET-CREDIT")
    assert total == [
        {
            "metric_code": "MET-CREDIT",
            "group_value": "",
            "row_count": 2,
            "numerator": 750000,
            "denominator": 1,
            "value": 750000,
            "unit": "cents",
            "certified": True,
        }
    ]
    grouped = warehouse_metrics.evaluate_metric(db, "MET-CREDIT", "DIM-KIND")
    assert [(row["group_value"], row["value"]) for row in grouped] == [
        ("hospital", 250000),
        ("hotel", 500000),
    ]
    with pytest.raises(StateError, match="not sliceable"):
        warehouse_metrics.evaluate_metric(db, "MET-CREDIT", "DIM-NOPE")


def test_average_ratio_and_count_are_exact(db: Database) -> None:
    warehouse_world(db)
    warehouse_metrics.add_metric(
        db,
        ACTOR,
        "MET-AVG",
        "Average credit",
        "customers",
        "average",
        "DATA-TEAM",
        "Mean credit limit",
        measure="credit_limit_cents",
        unit="cents",
    )
    average = warehouse_metrics.evaluate_metric(db, "MET-AVG")[0]
    # (500000 + 250000) / 2 = 375000 cents, stored as milli-cents.
    assert (average["numerator"], average["denominator"]) == (750000, 2)
    assert average["value"] == 375000000 and average["unit"] == "milli"
    assert average["certified"] is False
    make_item(db, code="SHT-Q", rental_cents=185, replacement_cents=2400)
    make_item(db, code="TWL-Q", name="Towel", rental_cents=95, replacement_cents=900)
    warehouse_metrics.add_metric(
        db,
        ACTOR,
        "MET-RENT-RATIO",
        "Rental over replacement",
        "items",
        "ratio_bps",
        "DATA-TEAM",
        "Rental as a share of replacement cost",
        measure="rental_cents",
        denominator_measure="replacement_cents",
    )
    ratio = warehouse_metrics.evaluate_metric(db, "MET-RENT-RATIO")[0]
    # 280 / 3300 = 848.48... bps, rounded once to 848.
    assert (ratio["numerator"], ratio["denominator"], ratio["value"]) == (280, 3300, 848)
    warehouse_metrics.add_metric(
        db,
        ACTOR,
        "MET-CUSTOMERS",
        "Customer count",
        "customers",
        "count",
        "DATA-TEAM",
        "How many customers",
    )
    assert warehouse_metrics.evaluate_metric(db, "MET-CUSTOMERS")[0]["value"] == 2


def test_formula_validation(db: Database) -> None:
    warehouse_world(db)
    with pytest.raises(ValidationError, match="measure must be a customers measure"):
        warehouse_metrics.add_metric(
            db,
            ACTOR,
            "MET-X",
            "Nope",
            "customers",
            "sum",
            "DATA-TEAM",
            "Nope",
            measure="email",
        )
    with pytest.raises(ValidationError, match="two different measures"):
        warehouse_metrics.add_metric(
            db,
            ACTOR,
            "MET-Y",
            "Nope",
            "customers",
            "ratio_bps",
            "DATA-TEAM",
            "Nope",
            measure="credit_limit_cents",
            denominator_measure="credit_limit_cents",
        )
    with pytest.raises(ValidationError, match="names no measure"):
        warehouse_metrics.add_metric(
            db,
            ACTOR,
            "MET-Z",
            "Nope",
            "customers",
            "count",
            "DATA-TEAM",
            "Nope",
            measure="credit_limit_cents",
        )


def test_certification_second_person_and_frozen_definition(db: Database) -> None:
    warehouse_world(db)
    warehouse_metrics.add_metric(
        db,
        ACTOR,
        "MET-DRAFT",
        "Draft metric",
        "customers",
        "sum",
        "DATA-TEAM",
        "Draft",
        measure="payment_terms_days",
        unit="days",
    )
    updated = warehouse_metrics.update_metric(
        db, ACTOR, "MET-DRAFT", measure="credit_limit_cents", unit="cents"
    )
    assert updated["version"] == 2 and updated["measure"] == "credit_limit_cents"
    with pytest.raises(ConflictError, match="second person"):
        warehouse_metrics.set_metric_status(db, ACTOR, "MET-DRAFT", "certified", on="2027-02-02")
    certified = warehouse_metrics.set_metric_status(
        db, SECOND, "MET-DRAFT", "certified", on="2027-02-02"
    )
    assert certified["certified_by"] == SECOND
    with pytest.raises(StateError, match="only a draft metric is editable"):
        warehouse_metrics.update_metric(db, ACTOR, "MET-DRAFT", unit="days")
    warehouse_metrics.set_metric_status(db, ACTOR, "MET-DRAFT", "deprecated")
    with pytest.raises(StateError, match="deprecated"):
        warehouse_metrics.evaluate_metric(db, "MET-DRAFT")
    with pytest.raises(StateError, match="only a certified metric"):
        warehouse_usage.record_usage(db, ACTOR, "MET-DRAFT", "BI-TEAM", "2027-02-03", 5)


def test_dimension_governance(db: Database) -> None:
    warehouse_world(db)
    with pytest.raises(ConflictError, match="already governs"):
        warehouse_dimensions.add_dimension(
            db, ACTOR, "DIM-KIND-2", "Kind again", "customers", "kind", "DATA-TEAM"
        )
    with pytest.raises(ValidationError, match="dimension"):
        warehouse_dimensions.add_dimension(
            db, ACTOR, "DIM-EMAIL", "Email", "customers", "email", "DATA-TEAM"
        )
    warehouse_dimensions.add_dimension(
        db, ACTOR, "DIM-CATEGORY", "Item category", "items", "category", "DATA-TEAM"
    )
    with pytest.raises(ConflictError, match="slices items"):
        warehouse_dimensions.link_metric_dimension(db, ACTOR, "MET-CREDIT", "DIM-CATEGORY")
    with pytest.raises(ConflictError, match="already sliceable"):
        warehouse_dimensions.link_metric_dimension(db, ACTOR, "MET-CREDIT", "DIM-KIND")


def test_usage_accumulates_and_reports(db: Database) -> None:
    warehouse_world(db)
    warehouse_usage.record_usage(db, ACTOR, "MET-CREDIT", "BI-TEAM", "2027-02-10", 40, 800)
    detail = warehouse_usage.record_usage(db, ACTOR, "MET-CREDIT", "BI-TEAM", "2027-02-10", 2, 20)
    assert detail["usage_queries"] == 42
    assert detail["usage_consumers"] == 1
    assert detail["last_used_on"] == "2027-02-10"
    warehouse_usage.record_usage(db, ACTOR, "MET-CREDIT", "FINANCE", "2027-02-11", 8, 80)
    top = warehouse_usage.usage_top(db, "2027-02-01", "2027-02-28")
    assert len(top) == 1
    assert top[0]["queries"] == 50 and top[0]["consumers"] == 2
    assert top[0]["rows_returned"] == 900
    # Fresh inside 30 days of 2027-03-01; stale inside 30 of 2027-04-01.
    assert warehouse_usage.stale_metrics(db, "2027-03-01", 30) == []
    stale = warehouse_usage.stale_metrics(db, "2027-04-01", 30)
    assert [row["metric_code"] for row in stale] == ["MET-CREDIT"]
    assert stale[0]["lifetime_queries"] == 50
