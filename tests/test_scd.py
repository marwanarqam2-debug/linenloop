"""Slowly-changing dimensions: capture, as-of, history, reconstruct."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import scd
from linenloop.contracts import add_contract
from linenloop.customers import add_customer, set_customer_status
from linenloop.db import Database
from linenloop.errors import NotFoundError, ValidationError
from linenloop.items import add_item


def _seed(db: Database) -> None:
    add_customer(
        db,
        ACTOR,
        "HTL-01",
        "Harbour",
        "hotel",
        credit_limit_cents=100000,
        payment_terms_days=30,
    )
    add_item(db, ACTOR, "SHT-Q", "Sheet", "sheet", 185, 2400)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", minimum_charge_cents=5000)


def test_first_capture_opens_intervals(db: Database) -> None:
    _seed(db)
    result = scd.capture_snapshot(db, ACTOR, "customer", effective_on="2027-01-01")
    assert result["entities"] == 1
    assert result["opened"] == 4  # status, credit limit, terms, kind
    assert result["closed"] == 0
    assert result["unchanged"] == 0
    assert all(change["initial"] for change in result["changed"])
    again = scd.capture_snapshot(db, ACTOR, "customer", effective_on="2027-01-02")
    assert again["opened"] == 0
    assert again["unchanged"] == 4
    assert again["changed"] == []


def test_change_closes_and_opens(db: Database) -> None:
    _seed(db)
    scd.capture_snapshot(db, ACTOR, "all", effective_on="2027-01-01")
    with db.write():
        db.execute("UPDATE customers SET credit_limit_cents = 150000 WHERE code = 'HTL-01'")
    set_customer_status(db, ACTOR, "HTL-01", "suspended")
    result = scd.capture_snapshot(db, ACTOR, "customer", effective_on="2027-02-01")
    assert result["opened"] == 2
    assert result["closed"] == 2
    changed = {(c["attribute"], c["old_value"], c["new_value"]) for c in result["changed"]}
    assert changed == {
        ("credit_limit_cents", 100000, 150000),
        ("status", "active", "suspended"),
    }
    before = scd.value_as_of(db, "customer", "HTL-01", "credit_limit_cents", "2027-01-31")
    assert before["found"] is True
    assert before["value"] == 100000
    assert before["effective_to"] == "2027-01-31"
    after = scd.value_as_of(db, "customer", "HTL-01", "credit_limit_cents", "2027-02-01")
    assert after["value"] == 150000
    assert after["effective_to"] is None
    too_early = scd.value_as_of(db, "customer", "HTL-01", "status", "2026-12-31")
    assert too_early["found"] is False
    assert too_early["value"] is None


def test_same_day_recapture_rewrites_open_interval(db: Database) -> None:
    _seed(db)
    scd.capture_snapshot(db, ACTOR, "item", effective_on="2027-01-01")
    with db.write():
        db.execute("UPDATE items SET rental_cents = 200 WHERE code = 'SHT-Q'")
    result = scd.capture_snapshot(db, ACTOR, "item", effective_on="2027-01-01")
    assert result["opened"] == 0
    assert result["closed"] == 0
    history = scd.history_for(db, "item", "SHT-Q", "rental_cents")
    assert len(history) == 1
    assert history[0]["new_value"] == 200
    assert history[0]["effective_from"] == "2027-01-01"


def test_history_changes_and_reconstruct(db: Database) -> None:
    _seed(db)
    scd.capture_snapshot(db, ACTOR, "all", effective_on="2027-01-01")
    with db.write():
        db.execute("UPDATE items SET rental_cents = 210 WHERE code = 'SHT-Q'")
    with db.write():
        db.execute("UPDATE contracts SET minimum_charge_cents = 7500 WHERE code = 'C-1'")
    scd.capture_snapshot(db, ACTOR, "all", effective_on="2027-03-01")
    history = scd.history_for(db, "item", "SHT-Q")
    assert [row["attribute"] for row in history] == [
        "rental_cents",
        "rental_cents",
        "replacement_cents",
        "status",
    ]
    february = scd.changes(db, "2027-02-01", "2027-02-28")
    assert february == []
    march = scd.changes(db, "2027-03-01", "2027-03-31")
    assert {(row["kind"], row["code"], row["attribute"]) for row in march} == {
        ("item", "SHT-Q", "rental_cents"),
        ("contract", "C-1", "minimum_charge_cents"),
    }
    assert all(row["initial"] is False for row in march)
    january = scd.changes(db, "2027-01-01", "2027-01-31", kind="contract")
    assert len(january) == 2
    assert all(row["initial"] is True for row in january)
    rebuilt = scd.reconstruct(db, "customer", "HTL-01", "2027-01-15")
    assert rebuilt["complete"] is True
    assert rebuilt["attributes"] == {
        "status": "active",
        "credit_limit_cents": 100000,
        "payment_terms_days": 30,
        "kind": "hotel",
    }
    partial = scd.reconstruct(db, "customer", "HTL-01", "2026-12-01")
    assert partial["complete"] is False
    assert partial["attributes"] == {}
    assert set(partial["missing"]) == {"status", "credit_limit_cents", "payment_terms_days", "kind"}
    with pytest.raises(NotFoundError, match="no customer history"):
        scd.reconstruct(db, "customer", "NOPE-1", "2027-01-15")


def test_validation_allowlists(db: Database) -> None:
    _seed(db)
    with pytest.raises(ValidationError, match="entity kind"):
        scd.capture_snapshot(db, ACTOR, "supplier")
    with pytest.raises(ValidationError, match="tracked customer attribute"):
        scd.value_as_of(db, "customer", "HTL-01", "email", "2027-01-01")
    with pytest.raises(ValidationError, match="tracked item attribute"):
        scd.history_for(db, "item", "SHT-Q", "rental_cents; DROP TABLE items")
    with pytest.raises(ValidationError, match="ISO date"):
        scd.value_as_of(db, "customer", "HTL-01", "status", "last week")
