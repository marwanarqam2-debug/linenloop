"""Data quality: rule kinds, quarantine lifecycle, scores, seeding."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import data_quality as dq
from linenloop import data_quality_runs as dqruns
from linenloop import dq_reports as dqr
from linenloop.contracts import add_contract
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import StateError, ValidationError
from linenloop.items import add_item


def _seed(db: Database) -> None:
    add_customer(db, ACTOR, "HTL-01", "Harbour", "hotel")
    add_customer(db, ACTOR, "HTL-02", "Harbour", "hotel")
    add_item(db, ACTOR, "SHT-Q", "Sheet", "sheet", 185, 2400)


def test_create_rule_validation(db: Database) -> None:
    rule = dq.create_rule(db, ACTOR, "R-1", "Names present", "not_null", "customers", "name")
    assert rule["params"] == {}
    assert rule["status"] == "active"
    with pytest.raises(ValidationError, match="table must be one of"):
        dq.create_rule(db, ACTOR, "R-2", "Bad", "not_null", "customers; DROP", "name")
    with pytest.raises(ValidationError, match="is not a column"):
        dq.create_rule(db, ACTOR, "R-3", "Bad", "not_null", "customers", "x; DROP TABLE")
    with pytest.raises(ValidationError, match="range needs a number column"):
        dq.create_rule(db, ACTOR, "R-4", "Bad", "range", "customers", "name", {"min": 0})
    with pytest.raises(ValidationError, match="range min must not exceed max"):
        dq.create_rule(
            db,
            ACTOR,
            "R-5",
            "Bad",
            "range",
            "items",
            "rental_cents",
            {"min": 10, "max": 1},
        )
    with pytest.raises(ValidationError, match="orphan needs params"):
        dq.create_rule(db, ACTOR, "R-6", "Bad", "orphan", "contracts", "customer_id")
    with pytest.raises(ValidationError, match="stale needs a date column"):
        dq.create_rule(db, ACTOR, "R-7", "Bad", "stale", "customers", "name", {"max_age_days": 30})
    with pytest.raises(ValidationError, match="no code column"):
        dq.create_rule(db, ACTOR, "R-8", "Bad", "duplicate_code", "stock_balances")
    with pytest.raises(ValidationError, match="rule kind"):
        dq.create_rule(db, ACTOR, "R-9", "Bad", "custom_sql", "customers", "name")


def test_not_null_and_unique_runs_quarantine(db: Database) -> None:
    _seed(db)
    dq.create_rule(db, ACTOR, "NAMES", "Names present", "not_null", "customers", "name")
    passed = dqruns.run_rule(db, ACTOR, "NAMES")
    assert passed["status"] == "pass"
    assert passed["checked"] == 2
    assert passed["violations"] == 0
    # Both customers share a name: unique quarantines both rows.
    dq.create_rule(db, ACTOR, "UNIQUE-NAME", "Names unique", "unique", "customers", "name")
    failed = dqruns.run_rule(db, ACTOR, "UNIQUE-NAME")
    assert failed["status"] == "fail"
    assert failed["checked"] == 2
    assert failed["violations"] == 2
    assert failed["detail"]["sample_row_ids"] == [1, 2]
    open_rows = dqr.list_quarantine(db)
    assert [(row["table_name"], row["row_id"]) for row in open_rows] == [
        ("customers", 1),
        ("customers", 2),
    ]
    assert open_rows[0]["reason"] == "name is duplicated"
    assert open_rows[0]["rule_code"] == "UNIQUE-NAME"


def test_range_orphan_stale_kinds(db: Database) -> None:
    _seed(db)
    # Raw corruption the domain refuses: a negative rental price.
    with db.write():
        db.execute("UPDATE items SET rental_cents = -5 WHERE code = 'SHT-Q'")
    dq.create_rule(db, ACTOR, "RENTAL", "Rental sane", "range", "items", "rental_cents", {"min": 0})
    result = dqruns.run_rule(db, ACTOR, "RENTAL")
    assert (result["checked"], result["violations"], result["status"]) == (1, 1, "fail")
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01")
    dq.create_rule(
        db,
        ACTOR,
        "CONTRACT-CUST",
        "Contracts reference customers",
        "orphan",
        "contracts",
        "customer_id",
        {"parent_table": "customers"},
    )
    assert dqruns.run_rule(db, ACTOR, "CONTRACT-CUST")["status"] == "pass"
    # An orphan the foreign key would refuse, inserted with FKs off to
    # simulate the manual edit the rule exists to catch.
    # The pragma must be set outside a transaction to take effect.
    db.execute("PRAGMA foreign_keys = OFF")
    with db.write():
        db.execute(
            "INSERT INTO contracts (code, customer_id, starts_on, status, created_at)"
            " VALUES ('C-ORPHAN', 999, '2027-01-01', 'draft', '2027-01-01T00:00:00')"
        )
    db.execute("PRAGMA foreign_keys = ON")
    orphan = dqruns.run_rule(db, ACTOR, "CONTRACT-CUST")
    assert (orphan["checked"], orphan["violations"]) == (2, 1)
    dq.create_rule(
        db,
        ACTOR,
        "CONTRACT-FRESH",
        "Contracts fresh",
        "stale",
        "contracts",
        "starts_on",
        {"max_age_days": 30},
    )
    stale = dqruns.run_rule(db, ACTOR, "CONTRACT-FRESH", as_of="2027-03-01")
    assert stale["violations"] == 2  # both started 2027-01-01, cutoff 2027-01-30
    fresh = dqruns.run_rule(db, ACTOR, "CONTRACT-FRESH", as_of="2027-01-15")
    assert fresh["status"] == "pass"


def test_quarantine_decide_lifecycle(db: Database) -> None:
    _seed(db)
    dq.create_rule(db, ACTOR, "UNIQUE-NAME", "Names unique", "unique", "customers", "name")
    dqruns.run_rule(db, ACTOR, "UNIQUE-NAME")
    entry = dqr.list_quarantine(db)[0]
    decided = dqr.decide_quarantine(db, "pat", int(entry["id"]), "accepted")
    assert decided["status"] == "accepted"
    assert decided["decided_by"] == "pat"
    assert decided["decided_at"] is not None
    with pytest.raises(StateError, match="already accepted"):
        dqr.decide_quarantine(db, ACTOR, int(entry["id"]), "fixed")
    with pytest.raises(ValidationError, match="quarantine decision"):
        dqr.decide_quarantine(db, ACTOR, int(entry["id"]), "ignored")
    with pytest.raises(ValidationError, match="no such quarantine"):
        dqr.decide_quarantine(db, ACTOR, 9999, "fixed")
    assert len(dqr.list_quarantine(db, status="open")) == 1
    assert len(dqr.list_quarantine(db, status="accepted")) == 1
    assert len(dqr.list_quarantine(db, status=None, table="customers")) == 2


def test_quality_score_uses_latest_run(db: Database) -> None:
    _seed(db)
    dq.create_rule(db, ACTOR, "UNIQUE-NAME", "Names unique", "unique", "customers", "name")
    dqruns.run_rule(db, ACTOR, "UNIQUE-NAME")
    scores = dqr.quality_score(db, "customers")
    assert scores == [
        {"table": "customers", "rules": 1, "checked": 2, "violations": 2, "score_bps": 0}
    ]
    # Fix the data, re-run: the score recovers instead of averaging.
    with db.write():
        db.execute("UPDATE customers SET name = 'Airport' WHERE code = 'HTL-02'")
    dqruns.run_rule(db, ACTOR, "UNIQUE-NAME")
    assert dqr.quality_score(db, "customers")[0]["score_bps"] == 10000
    assert dqr.quality_score(db, "items") == [
        {"table": "items", "rules": 0, "checked": 0, "violations": 0, "score_bps": None}
    ]
    with pytest.raises(ValidationError, match="table must be one of"):
        dqr.quality_score(db, "payroll")


def test_seed_builtin_rules_idempotent_and_run_all(db: Database) -> None:
    _seed(db)
    first = dqr.seed_builtin_rules(db, ACTOR)
    assert len(first["created"]) == len(dqr.BUILTIN_RULES)
    assert first["existing"] == []
    second = dqr.seed_builtin_rules(db, ACTOR)
    assert second["created"] == []
    assert len(second["existing"]) == len(dqr.BUILTIN_RULES)
    results = dqruns.run_all(db, ACTOR)
    assert len(results) == len(dqr.BUILTIN_RULES)
    assert all(row["status"] == "pass" for row in results)
    runs = dqr.list_runs(db, rule_code="DQ-CUST-DUP")
    assert len(runs) == 1
    assert runs[0]["table_name"] == "customers"
    dq.retire_rule(db, ACTOR, "DQ-CUST-DUP")
    with pytest.raises(StateError, match="already retired"):
        dq.retire_rule(db, ACTOR, "DQ-CUST-DUP")
    with pytest.raises(StateError, match="retired and cannot run"):
        dqruns.run_rule(db, ACTOR, "DQ-CUST-DUP")
    assert len(dqruns.run_all(db, ACTOR)) == len(dqr.BUILTIN_RULES) - 1
