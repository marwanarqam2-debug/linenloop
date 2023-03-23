"""Deterministic bulk fixture generation."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import load_fixtures
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def test_presets() -> None:
    presets = {entry["scale"]: entry for entry in load_fixtures.presets()}
    assert set(presets) == {"small", "medium", "large"}
    assert presets["small"]["customers"] == 20
    assert presets["large"]["pieces"] == 5000
    assert presets["small"]["total_rows"] == 430


def test_generate_small_exact_counts(db: Database) -> None:
    report = load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=7)
    assert report["counts"] == {
        "customers": 20,
        "items": 10,
        "contracts": 20,
        "contract_lines": 40,
        "deliveries": 40,
        "delivery_lines": 80,
        "invoices": 20,
        "invoice_lines": 40,
        "stock_balances": 10,
        "pieces": 100,
        "audit_log": 50,
    }
    assert report["total_rows"] == 430
    assert report["foreign_key_violations"] == 0
    assert report["table_counts"]["customers"] == 20
    row = db.query_one("SELECT code, kind FROM customers ORDER BY code LIMIT 1")
    assert row == {"code": "LF7-C00001", "kind": "hospital"}
    # Invoice arithmetic holds: total = subtotal + tax, lines sum up.
    bad = db.query_one(
        "SELECT COUNT(*) AS n FROM invoices WHERE total_cents != subtotal_cents + tax_cents"
    )
    assert bad is not None and bad["n"] == 0
    line_bad = db.query_one(
        "SELECT COUNT(*) AS n FROM invoices inv WHERE inv.subtotal_cents !="
        " (SELECT COALESCE(SUM(amount_cents), 0) FROM invoice_lines"
        "  WHERE invoice_id = inv.id)"
    )
    assert line_bad is not None and line_bad["n"] == 0
    run = load_fixtures.get_run(db, "LF-1")
    assert run["scale"] == "small"
    assert run["seed"] == 7
    assert [row["code"] for row in load_fixtures.list_runs(db)] == ["LF-1"]


def test_generate_is_deterministic(db: Database) -> None:
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=3)
    first = db.query("SELECT code, credit_limit_cents FROM customers ORDER BY code")
    other = Database(":memory:")
    try:
        other.migrate()
        load_fixtures.generate(other, ACTOR, "LF-1", "small", seed=3)
        second = other.query("SELECT code, credit_limit_cents FROM customers ORDER BY code")
        quantities_a = db.query(
            "SELECT quantity_planned FROM delivery_lines ORDER BY delivery_id, item_id, kind"
        )
        quantities_b = other.query(
            "SELECT quantity_planned FROM delivery_lines ORDER BY delivery_id, item_id, kind"
        )
    finally:
        other.close()
    assert first == second
    assert quantities_a == quantities_b


def test_generate_refuses_populated_database(db: Database) -> None:
    make_customer(db)
    with pytest.raises(ConflictError):
        load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1)
    report = load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1, force=True)
    assert report["counts"]["customers"] == 20
    # Same seed again collides on codes even with force.
    with pytest.raises(ConflictError):
        load_fixtures.generate(db, ACTOR, "LF-2", "small", seed=1, force=True)
    # A different seed coexists.
    load_fixtures.generate(db, ACTOR, "LF-3", "small", seed=2, force=True)
    row = db.query_one("SELECT COUNT(*) AS n FROM customers")
    assert row is not None and row["n"] == 41


def test_generate_counts_custom_shape(db: Database) -> None:
    counts = {
        "customers": 3,
        "items": 2,
        "contracts": 3,
        "deliveries": 5,
        "invoices": 2,
        "pieces": 9,
        "audit": 4,
    }
    report = load_fixtures.generate_counts(db, ACTOR, "LF-C", counts, seed=5)
    assert report["scale"] == "custom"
    assert report["counts"]["delivery_lines"] == 10
    assert report["counts"]["pieces"] == 9
    with pytest.raises(ValidationError):
        load_fixtures.generate(db, ACTOR, "LF-X", "huge", seed=1)
    with pytest.raises(ConflictError):
        load_fixtures.generate_counts(
            db, ACTOR, "LF-Y", {"customers": 0, "items": 2, "contracts": 1}, seed=9
        )


def test_verify_fixtures(db: Database) -> None:
    assert load_fixtures.verify_fixtures(db, seed=7)["ok"] is False
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=7)
    report = load_fixtures.verify_fixtures(db, seed=7)
    assert report == {
        "seed": 7,
        "customers": 20,
        "invoices_with_bad_totals": 0,
        "deliveries_without_lines": 0,
        "foreign_key_violations": 0,
        "ok": True,
    }
