import sqlite3
from pathlib import Path

import pytest

from linenloop.db import Database, require_actor
from linenloop.errors import ValidationError
from linenloop.migrations import MIGRATIONS

LATEST = MIGRATIONS[-1][0]


def test_migrate_is_idempotent(db: Database) -> None:
    assert db.migrate() == LATEST
    assert db.migrate() == LATEST


def test_write_rolls_back_on_failure(db: Database) -> None:
    with pytest.raises(RuntimeError), db.write():
        db.execute(
            "INSERT INTO customers (code, name, kind, created_at)"
            " VALUES ('X1', 'X', 'hotel', '2026-12-24')"
        )
        raise RuntimeError("crash mid-write")
    assert db.query("SELECT * FROM customers") == []


def test_actor_required() -> None:
    assert require_actor(" sam ") == "sam"
    with pytest.raises(ValidationError):
        require_actor("  ")
    with pytest.raises(ValidationError):
        require_actor(None)


def test_migration_script_may_contain_semicolons_in_comments() -> None:
    # The stock_balances DDL carries an explanatory comment containing a
    # semicolon; a naive split on ';' would truncate that statement.
    database = Database(":memory:")
    try:
        assert database.migrate() == LATEST
        tables = {
            row["name"]
            for row in database.query("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        assert "stock_balances" in tables
    finally:
        database.close()


def test_migration_upgrade_from_v1_preserves_data(tmp_path: Path) -> None:
    """A database created by the first release migrates to latest intact."""
    path = tmp_path / "old.db"
    database = Database(path)
    # Apply only migration 1, as the v0.1.0 build would have.
    with database.write():
        database.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
        pending = ""
        for line in MIGRATIONS[0][1].splitlines(keepends=True):
            pending += line
            if sqlite3.complete_statement(pending):
                if pending.strip().strip(";").strip():
                    database.execute(pending)
                pending = ""
        database.execute("INSERT INTO schema_version (version) VALUES (1)")
        database.execute(
            "INSERT INTO customers (code, name, kind, created_at)"
            " VALUES ('HTL-01', 'Harbour Hotel', 'hotel', '2026-12-24')"
        )
    assert database.migrate() == LATEST
    assert database.query("SELECT code FROM customers")[0]["code"] == "HTL-01"
    tables = {
        row["name"] for row in database.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    assert {
        "customer_sites",
        "rate_cards",
        "charges",
        "routes",
        "staff",
        "roster_shifts",
        "inspections",
        "incidents",
    } <= tables
    database.close()


def test_schema_version_literal_matches_migrations() -> None:
    from linenloop.db import SCHEMA_VERSION

    assert SCHEMA_VERSION == MIGRATIONS[-1][0] == len(MIGRATIONS)


def test_migrate_refuses_newer_schema(db: Database) -> None:
    from linenloop.db import SCHEMA_VERSION
    from linenloop.errors import EnvironmentError_

    db.execute("UPDATE schema_version SET version = ?", (SCHEMA_VERSION + 1,))
    with pytest.raises(EnvironmentError_, match="newer than this build"):
        db.migrate()


def test_foreign_key_indexes_exist(db: Database) -> None:
    names = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'index'")
    }
    assert {
        "idx_invoice_lines_invoice",
        "idx_payments_invoice",
        "idx_deposit_applications_invoice",
        "idx_event_bill_lines_bill",
        "idx_esg_finding_responses_finding",
    } <= names
    plan = db.query("EXPLAIN QUERY PLAN SELECT * FROM invoice_lines WHERE invoice_id = 1")
    assert any("USING INDEX" in str(row["detail"]) for row in plan)


def test_report_indexes_exist(db: Database) -> None:
    names = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'index'")
    }
    assert {"idx_audit_action", "idx_deliveries_day_status", "idx_contracts_status"} <= names
