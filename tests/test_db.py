import pytest

from linenloop.db import Database, require_actor
from linenloop.errors import ValidationError


def test_migrate_is_idempotent(db: Database) -> None:
    assert db.migrate() == 1
    assert db.migrate() == 1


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
