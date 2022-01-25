from pathlib import Path

import pytest

from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import PartialError, ValidationError
from linenloop.portability import (
    backup_database,
    export_snapshot,
    import_snapshot,
    restore_database,
)


def test_export_import_round_trip(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    snapshot = export_snapshot(db)
    other = Database(":memory:")
    other.migrate()
    try:
        result = import_snapshot(other, "sam", snapshot)
        assert result["imported"]["customers"] == 1
        assert other.query("SELECT code FROM customers")[0]["code"] == "HTL-01"
    finally:
        other.close()


def test_import_reports_partial_and_unknown_fields(db: Database) -> None:
    snapshot = {
        "format": "linenloop-export", "version": 1,
        "customers": [
            {"code": "A1", "name": "A", "kind": "hotel", "created_at": "2026-12-24"},
            {"code": "A2", "name": "B", "kind": "hotel", "bogus": 1,
             "created_at": "2026-12-24"},
        ],
    }
    with pytest.raises(PartialError):
        import_snapshot(db, "sam", snapshot)
    assert [row["code"] for row in db.query("SELECT code FROM customers")] == ["A1"]
    with pytest.raises(ValidationError):
        import_snapshot(db, "sam", {"format": "other", "version": 1})


def test_backup_and_restore(tmp_path: Path) -> None:
    source = Database(tmp_path / "plant.db")
    source.migrate()
    add_customer(source, "sam", "HTL-01", "Harbour Hotel", "hotel")
    backup = backup_database(source, tmp_path / "backup.db")
    source.close()
    restored = restore_database(backup, tmp_path / "restored.db")
    check = Database(restored)
    try:
        assert check.query("SELECT code FROM customers")[0]["code"] == "HTL-01"
    finally:
        check.close()
