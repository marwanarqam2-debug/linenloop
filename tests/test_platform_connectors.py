"""Connectors: mapping validation, dry-run, apply, row errors."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import ACTOR, make_customer
from linenloop import connector_runs, connectors
from linenloop.connector_source import convert_row, parse_source
from linenloop.db import Database
from linenloop.errors import PartialError, StateError, ValidationError

CUSTOMER_MAPPING: dict[str, Any] = {
    "code": {"source": "Ref", "transform": "upper"},
    "name": {"source": "Hotel Name", "transform": "trim"},
    "kind": {"default": "hotel"},
    "email": {"source": "Email", "transform": "lower"},
    "credit_limit": {"source": "Credit", "transform": "cents"},
    "payment_terms_days": {"source": "Terms", "transform": "int"},
}

CSV_TEXT = (
    "Ref,Hotel Name,Email,Credit,Terms,Notes\n"
    "htl-02, Seaside ,JO@EXAMPLE.COM,250.00,14,vip\n"
    "htl-03,Cliff House,cliff@example.com,0,30,\n"
)


def definition(**overrides: Any) -> dict[str, Any]:
    document: dict[str, Any] = {
        "code": "supplier-hotels",
        "name": "Supplier hotels",
        "target_entity": "customers",
        "source_format": "csv",
        "mapping": CUSTOMER_MAPPING,
    }
    document.update(overrides)
    return document


def write(tmp_path: Path, text: str, name: str = "hotels.csv") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_create_connector_canonicalises_mapping(db: Database) -> None:
    row = connectors.create_connector(db, ACTOR, definition())
    assert row["status"] == "active"
    mapping = json.loads(str(row["mapping"]))
    assert mapping["code"] == {"source": "Ref", "transform": "upper"}
    assert mapping["kind"] == {"default": "hotel"}


@pytest.mark.parametrize(
    "overrides, message",
    [
        ({"target_entity": "invoices"}, "target entity must be one of"),
        ({"source_format": "xml"}, "source format must be one of"),
        ({"mapping": {"code": "Ref"}}, "unmapped"),
        ({"mapping": {**CUSTOMER_MAPPING, "status": "State"}}, "unknown customers field"),
        (
            {"mapping": {**CUSTOMER_MAPPING, "name": {"source": "N", "transform": "cents"}}},
            "cannot feed text",
        ),
        (
            {"mapping": {**CUSTOMER_MAPPING, "name": {"source": "N", "transform": "eval"}}},
            "unknown transform",
        ),
        ({"mapping": {**CUSTOMER_MAPPING, "name": {}}}, "needs a source or a default"),
        ({"mapping": {}}, "non-empty"),
        ({"surprise": 1}, "unknown key"),
    ],
)
def test_definition_refusals(db: Database, overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        connectors.create_connector(db, ACTOR, definition(**overrides))


def test_dry_run_validates_without_creating(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(db, ACTOR, definition())
    run = connector_runs.run_connector(
        db, ACTOR, "supplier-hotels", write(tmp_path, CSV_TEXT), base_dir=tmp_path
    )
    assert run["code"] == "supplier-hotels-0001"
    assert (run["mode"], run["status"]) == ("dry_run", "ok")
    assert (run["rows_total"], run["rows_ok"], run["rows_failed"]) == (2, 2, 0)
    assert run["summary"]["created"] == ["HTL-02", "HTL-03"]
    assert run["summary"]["ignored_columns"] == ["Notes"]
    assert run["source_name"] == "hotels.csv"
    assert db.query_one("SELECT COUNT(*) AS n FROM customers")["n"] == 0
    # Dry-run creators rolled back, audit included.
    audits = db.query("SELECT action FROM audit_log WHERE action LIKE 'customer.%'")
    assert audits == []


def test_apply_creates_through_domain(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(db, ACTOR, definition())
    run = connector_runs.run_connector(
        db,
        ACTOR,
        "supplier-hotels",
        write(tmp_path, CSV_TEXT),
        mode="apply",
        base_dir=tmp_path,
    )
    assert run["status"] == "ok"
    row = db.query_one("SELECT * FROM customers WHERE code = 'HTL-02'")
    assert row["name"] == "Seaside"
    assert row["kind"] == "hotel"
    assert row["email"] == "jo@example.com"
    assert row["credit_limit_cents"] == 25000
    assert row["payment_terms_days"] == 14


def test_partial_apply_commits_good_rows_and_raises(db: Database, tmp_path: Path) -> None:
    make_customer(db, code="HTL-02")
    connectors.create_connector(db, ACTOR, definition())
    text = CSV_TEXT + "htl-04,,bad-email,10.00,30,\n"
    with pytest.raises(PartialError, match="run supplier-hotels-0001 partially") as caught:
        connector_runs.run_connector(
            db,
            ACTOR,
            "supplier-hotels",
            write(tmp_path, text),
            mode="apply",
            base_dir=tmp_path,
        )
    assert caught.value.exit_status == 1
    assert caught.value.code == "partial"
    # HTL-03 committed; HTL-02 duplicate and HTL-04 blank name failed.
    codes = [r["code"] for r in db.query("SELECT code FROM customers ORDER BY code")]
    assert codes == ["HTL-02", "HTL-03"]
    run = connector_runs.get_connector_run(db, "supplier-hotels-0001")
    assert (run["status"], run["rows_ok"], run["rows_failed"]) == ("partial", 1, 2)
    errors = connector_runs.list_row_errors(db, run["code"])
    assert [e["row_number"] for e in errors] == [2, 4]
    assert "already exists" in str(errors[0]["message"])


def test_dry_run_row_errors_recorded_not_raised(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(db, ACTOR, definition())
    text = (
        "Ref,Hotel Name,Email,Credit,Terms\n"
        "htl-02,Seaside,not-an-email,10.00,30\n"
        "htl-02,Duplicate,dup@example.com,10.00,30\n"
        "htl-05,Bad Credit,bad@example.com,1.234,30\n"
    )
    run = connector_runs.run_connector(
        db, ACTOR, "supplier-hotels", write(tmp_path, text), base_dir=tmp_path
    )
    assert (run["status"], run["rows_ok"], run["rows_failed"]) == ("failed", 0, 3)
    errors = connector_runs.list_row_errors(db, run["code"])
    messages = " | ".join(str(e["message"]) for e in errors)
    assert "appears twice in the file" in messages
    assert "fractional cents" in messages


def test_json_source_and_integer_cents(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(
        db,
        ACTOR,
        definition(
            code="item-feed",
            target_entity="items",
            source_format="json",
            mapping={
                "code": "sku",
                "name": "title",
                "category": {"default": "sheet"},
                "rental": "rental_cents",
                "replacement": {"source": "replacement", "transform": "cents"},
            },
        ),
    )
    source = write(
        tmp_path,
        json.dumps(
            [{"sku": "SHT-Q", "title": "Queen sheet", "rental_cents": 185, "replacement": "24.00"}]
        ),
        "items.json",
    )
    run = connector_runs.run_connector(
        db, ACTOR, "item-feed", source, mode="apply", base_dir=tmp_path
    )
    assert run["status"] == "ok"
    item = db.query_one("SELECT * FROM items WHERE code = 'SHT-Q'")
    assert (item["rental_cents"], item["replacement_cents"]) == (185, 2400)


def test_json_float_money_refused(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(
        db,
        ACTOR,
        definition(
            code="item-feed",
            target_entity="items",
            source_format="json",
            mapping={
                "code": "sku",
                "name": "title",
                "category": {"default": "sheet"},
                "rental": "rental",
                "replacement": "replacement",
            },
        ),
    )
    source = write(
        tmp_path,
        json.dumps([{"sku": "SHT-Q", "title": "Sheet", "rental": 1.85, "replacement": 2400}]),
        "items.json",
    )
    run = connector_runs.run_connector(db, ACTOR, "item-feed", source, base_dir=tmp_path)
    assert run["rows_failed"] == 1
    errors = connector_runs.list_row_errors(db, run["code"])
    assert errors[0]["field"] == "rental"
    assert "integer cents" in str(errors[0]["message"])


def test_missing_mapped_column_and_traversal_refused(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(db, ACTOR, definition())
    with pytest.raises(ValidationError, match="missing mapped column"):
        connector_runs.run_connector(
            db,
            ACTOR,
            "supplier-hotels",
            write(tmp_path, "Ref,Name\nA,B\n"),
            base_dir=tmp_path,
        )
    with pytest.raises(ValidationError, match="escapes its base"):
        connector_runs.run_connector(
            db, ACTOR, "supplier-hotels", "../hotels.csv", base_dir=tmp_path
        )
    assert connector_runs.list_connector_runs(db) == []


def test_disabled_connector_cannot_run_and_remap_rules(db: Database, tmp_path: Path) -> None:
    connectors.create_connector(db, ACTOR, definition())
    with pytest.raises(StateError, match="disable it before remapping"):
        connectors.update_connector_mapping(db, ACTOR, "supplier-hotels", CUSTOMER_MAPPING)
    connectors.set_connector_status(db, ACTOR, "supplier-hotels", "disabled")
    with pytest.raises(StateError, match="cannot run"):
        connector_runs.run_connector(
            db, ACTOR, "supplier-hotels", write(tmp_path, CSV_TEXT), base_dir=tmp_path
        )
    row = connectors.update_connector_mapping(
        db, ACTOR, "supplier-hotels", {**CUSTOMER_MAPPING, "kind": {"default": "spa"}}
    )
    assert json.loads(str(row["mapping"]))["kind"] == {"default": "spa"}
    connectors.set_connector_status(db, ACTOR, "supplier-hotels", "active")
    run = connector_runs.run_connector(
        db,
        ACTOR,
        "supplier-hotels",
        write(tmp_path, CSV_TEXT),
        mode="apply",
        base_dir=tmp_path,
    )
    assert run["status"] == "ok"
    assert db.query_one("SELECT kind FROM customers WHERE code = 'HTL-02'")["kind"] == "spa"


def test_create_from_definition_file(db: Database, tmp_path: Path) -> None:
    path = write(tmp_path, json.dumps(definition()), "connector.json")
    row = connectors.create_connector_file(db, ACTOR, path.name, tmp_path)
    assert row["code"] == "supplier-hotels"
    with pytest.raises(ValidationError, match="escapes its base"):
        connectors.create_connector_file(db, ACTOR, "../connector.json", tmp_path)


def test_source_bounds_and_shape() -> None:
    with pytest.raises(ValidationError, match="duplicate columns"):
        parse_source("csv", "A,A\n1,2\n")
    with pytest.raises(ValidationError, match="array of objects"):
        parse_source("json", '{"a": 1}')
    with pytest.raises(ValidationError, match="not a scalar"):
        parse_source("json", '[{"a": {"b": 1}}]')
    columns, rows = parse_source("csv", "A,B\n1,2\n")
    assert columns == ["A", "B"]
    assert rows == [(2, {"A": "1", "B": "2"})]


def test_convert_row_defaults_and_required() -> None:
    mapping = connectors.validate_mapping("customers", CUSTOMER_MAPPING)
    values, errors = convert_row("customers", mapping, {"Ref": "x-1"})
    assert values["code"] == "X-1"
    assert values["kind"] == "hotel"
    assert {field for field, _ in errors} == {"name"}
    assert values["email"] is None


def test_convert_row_kinds_and_errors() -> None:
    mapping = connectors.validate_mapping(
        "plants",
        {
            "code": "Ref",
            "name": "Name",
            "daily_capacity_grams": {"source": "Cap", "transform": "int"},
            "is_default": {"source": "Main", "transform": "bool"},
        },
    )
    values, errors = convert_row(
        "plants",
        mapping,
        {"Ref": "NORTH", "Name": "North", "Cap": "120000", "Main": "yes"},
    )
    assert errors == []
    assert values["daily_capacity_grams"] == 120000
    assert values["is_default"] is True
    _values, errors = convert_row(
        "plants",
        mapping,
        {"Ref": "NORTH", "Name": "North", "Cap": "lots", "Main": "maybe"},
    )
    assert {field for field, _ in errors} == {"daily_capacity_grams", "is_default"}


def test_source_shape_refusals() -> None:
    with pytest.raises(ValidationError, match="fields, header has"):
        parse_source("csv", "A,B\n1\n")
    with pytest.raises(ValidationError, match="blank column"):
        parse_source("csv", "A,\n1,2\n")
    with pytest.raises(ValidationError, match="not a JSON object"):
        parse_source("json", "[1]")
    with pytest.raises(ValidationError, match="exceeds 2000"):
        parse_source("csv", "A\n" + "x" * 2001 + "\n")
    with pytest.raises(ValidationError, match="empty"):
        parse_source("csv", "")
