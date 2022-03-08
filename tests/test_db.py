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
