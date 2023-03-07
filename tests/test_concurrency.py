"""Locking helpers under real concurrent connections.

Writers use separate ``Database`` connections to one file and a
barrier so they genuinely contend; assertions are on invariants
(final totals, no lost updates, typed errors), never on timing.
Total deliberate sleeping stays well under half a second.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import pytest

from conftest import ACTOR, make_customer
from linenloop import concurrency
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, ValidationError


@pytest.fixture()
def file_path(tmp_path: Path) -> Path:
    path = tmp_path / "plant.db"
    database = Database(path)
    database.migrate()
    make_customer(database)
    database.close()
    return path


def test_with_retry_succeeds_after_lock_clears() -> None:
    attempts = {"n": 0}

    def flaky() -> str:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise sqlite3.OperationalError("database is locked")
        return "done"

    assert concurrency.with_retry(flaky, attempts=5, backoff_ms=1) == "done"
    assert attempts["n"] == 3


def test_with_retry_exhaustion_is_typed() -> None:
    def always_locked() -> None:
        raise sqlite3.OperationalError("database table is locked")

    with pytest.raises(concurrency.LockTimeoutError) as caught:
        concurrency.with_retry(always_locked, attempts=3, backoff_ms=1)
    assert caught.value.code == "lock_timeout"
    assert caught.value.exit_status == 2


def test_with_retry_does_not_retry_real_errors() -> None:
    calls = {"n": 0}

    def broken() -> None:
        calls["n"] += 1
        raise sqlite3.OperationalError("no such table: nope")

    with pytest.raises(sqlite3.OperationalError):
        concurrency.with_retry(broken, attempts=5, backoff_ms=1)
    assert calls["n"] == 1
    with pytest.raises(ValidationError):
        concurrency.with_retry(lambda: 1, attempts=0)


def test_apply_pragmas(db: Database) -> None:
    result = concurrency.apply_pragmas(db, busy_timeout_ms=2500, synchronous="full")
    assert result["busy_timeout_ms"] == 2500
    assert result["synchronous"] == "full"
    assert result["synchronous_value"] == 2
    status = concurrency.lock_status(db)
    assert status["busy_timeout_ms"] == 2500
    with pytest.raises(ValidationError):
        concurrency.apply_pragmas(db, synchronous="yolo")
    with pytest.raises(ValidationError):
        concurrency.apply_pragmas(db, busy_timeout_ms=-1)


def update_customer(db: Database, token: str, changes: dict[str, object]) -> object:
    return concurrency.update_if_unchanged(db, ACTOR, "customers", "HTL-01", token, changes)


def test_update_if_unchanged(db: Database) -> None:
    customer = make_customer(db)
    updated = update_customer(
        db, str(customer["created_at"]), {"name": "Harbour Grand", "credit_limit_cents": 500000}
    )
    assert updated["name"] == "Harbour Grand"
    assert updated["credit_limit_cents"] == 500000
    with pytest.raises(ConflictError):
        concurrency.update_if_unchanged(
            db,
            ACTOR,
            "customers",
            "HTL-01",
            "1999-01-01T00:00:00+00:00",
            {"name": "Stale edit"},
        )
    row = db.query_one("SELECT name FROM customers WHERE code = 'HTL-01'")
    assert row is not None and row["name"] == "Harbour Grand"
    with pytest.raises(NotFoundError):
        concurrency.update_if_unchanged(
            db, ACTOR, "customers", "NOPE", str(customer["created_at"]), {"name": "x"}
        )
    with pytest.raises(ConflictError):
        concurrency.update_if_unchanged(
            db,
            ACTOR,
            "customers",
            "HTL-01",
            str(customer["created_at"]),
            {"code": "NEW-CODE"},
        )
    with pytest.raises(ValidationError):
        concurrency.update_if_unchanged(
            db, ACTOR, "customers; DROP TABLE customers", "HTL-01", "x", {"name": "y"}
        )


def test_batch_order_and_apply(db: Database) -> None:
    first = make_customer(db, code="A-1", name="Alpha")
    second = make_customer(db, code="B-2", name="Beta")
    assert concurrency.batch_update_order(["B-2", "A-1"]) == ["A-1", "B-2"]
    with pytest.raises(ConflictError):
        concurrency.batch_update_order(["A-1", "A-1"])
    results = concurrency.apply_batch_updates(
        db,
        ACTOR,
        "customers",
        {
            "B-2": (str(second["created_at"]), {"name": "Beta Grand"}),
            "A-1": (str(first["created_at"]), {"name": "Alpha Grand"}),
        },
    )
    assert [row["code"] for row in results] == ["A-1", "B-2"]
    assert [row["name"] for row in results] == ["Alpha Grand", "Beta Grand"]
    # One stale entry rolls the whole batch back.
    with pytest.raises(ConflictError):
        concurrency.apply_batch_updates(
            db,
            ACTOR,
            "customers",
            {
                "A-1": (str(first["created_at"]), {"name": "Should not stick"}),
                "B-2": ("1999-01-01T00:00:00+00:00", {"name": "Stale"}),
            },
        )
    row = db.query_one("SELECT name FROM customers WHERE code = 'A-1'")
    assert row is not None and row["name"] == "Alpha Grand"


def test_concurrent_writers_no_lost_updates(file_path: Path) -> None:
    """Eight writers increment one counter through retry; total is exact."""
    setup = Database(file_path)
    with setup.write():
        setup.execute("UPDATE customers SET credit_limit_cents = 0 WHERE code = 'HTL-01'")
    setup.close()
    barrier = threading.Barrier(8)
    errors: list[BaseException] = []

    def writer() -> None:
        database = Database(file_path)
        try:
            concurrency.apply_pragmas(database, busy_timeout_ms=5000)
            barrier.wait(timeout=10)
            for _ in range(10):

                def increment() -> None:
                    with database.write():
                        database.execute(
                            "UPDATE customers"
                            " SET credit_limit_cents = credit_limit_cents + 1"
                            " WHERE code = 'HTL-01'"
                        )

                concurrency.with_retry(increment, attempts=20, backoff_ms=5)
        except BaseException as exc:  # collected, asserted below
            errors.append(exc)
        finally:
            database.close()

    threads = [threading.Thread(target=writer) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert errors == []
    check = Database(file_path)
    try:
        row = check.query_one("SELECT credit_limit_cents FROM customers WHERE code = 'HTL-01'")
        assert row is not None and row["credit_limit_cents"] == 80
    finally:
        check.close()


def test_reader_during_write(file_path: Path) -> None:
    """A reader sees the pre-transaction state while a writer holds it."""
    writer = Database(file_path)
    reader = Database(file_path)
    try:
        concurrency.apply_pragmas(reader, busy_timeout_ms=100)
        with writer.write():
            writer.execute("UPDATE customers SET name = 'Uncommitted' WHERE code = 'HTL-01'")
            row = reader.query_one("SELECT name FROM customers WHERE code = 'HTL-01'")
            assert row is not None and row["name"] == "Harbour Hotel"
        row = reader.query_one("SELECT name FROM customers WHERE code = 'HTL-01'")
        assert row is not None and row["name"] == "Uncommitted"
    finally:
        writer.close()
        reader.close()


def test_lock_timeout_surfaces_typed_error(file_path: Path) -> None:
    """A held write lock plus a tiny retry budget raises LockTimeoutError."""
    holder = Database(file_path)
    contender = Database(file_path)
    try:
        concurrency.apply_pragmas(contender, busy_timeout_ms=0)
        with holder.write():
            holder.execute("UPDATE customers SET name = 'Held' WHERE code = 'HTL-01'")

            def attempt() -> None:
                with contender.write():
                    contender.execute("UPDATE customers SET name = 'Nope' WHERE code = 'HTL-01'")

            with pytest.raises(concurrency.LockTimeoutError):
                concurrency.with_retry(attempt, attempts=2, backoff_ms=1)
    finally:
        holder.close()
        contender.close()
