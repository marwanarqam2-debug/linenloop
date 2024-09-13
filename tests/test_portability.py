import sys
from pathlib import Path

import pytest

from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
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
        "format": "linenloop-export",
        "version": 1,
        "customers": [
            {"code": "A1", "name": "A", "kind": "hotel", "created_at": "2026-12-24"},
            {"code": "A2", "name": "B", "kind": "hotel", "bogus": 1, "created_at": "2026-12-24"},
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


def test_export_covers_deliveries_wash_routes_and_charges(db: Database) -> None:
    from conftest import make_contract, make_customer, make_item
    from linenloop.charges import add_charge
    from linenloop.deliveries import add_delivery_line, plan_delivery
    from linenloop.laundry import add_batch_line, create_batch
    from linenloop.routes import add_stop, create_route
    from linenloop.vehicles import add_vehicle

    make_customer(db)
    make_item(db, weight_grams=650)
    make_contract(db)
    plan_delivery(db, "sam", "D-1", "C-1", "2027-02-01")
    add_delivery_line(db, "sam", "D-1", "SHT-Q", "deliver", 50)
    create_batch(db, "sam", "W-1", "standard", 100_000)
    add_batch_line(db, "sam", "W-1", "SHT-Q", 10)
    add_vehicle(db, "sam", "VAN-1", "Sprinter", 800_000, 2000)
    create_route(db, "sam", "R-1", "Monday", "2027-02-01", "VAN-1")
    add_stop(db, "sam", "R-1", "D-1")
    add_charge(db, "sam", "CH-1", "HTL-01", "SHT-Q", "loss", 1, "2027-02-01")
    snapshot = export_snapshot(db)
    other = Database(":memory:")
    other.migrate()
    try:
        result = import_snapshot(other, "sam", snapshot)
        assert result["failures"] == []
        assert result["imported"]["deliveries"] == 1
        assert result["imported"]["route_stops"] == 1
        assert result["imported"]["wash_lines"] == 1
        assert result["imported"]["charges"] == 1
        assert other.query("SELECT code FROM routes")[0]["code"] == "R-1"
    finally:
        other.close()


def test_import_refuses_unknown_tables_and_future_versions(db: Database) -> None:
    with pytest.raises(ValidationError):
        import_snapshot(db, "sam", {"format": "linenloop-export", "version": 99})
    with pytest.raises(ValidationError):
        import_snapshot(db, "sam", {"format": "linenloop-export", "version": 1, "secrets": []})
    with pytest.raises(ValidationError):
        import_snapshot(
            db, "sam", {"format": "linenloop-export", "version": 1, "customers": "nope"}
        )


def test_import_row_failures_are_reported_by_position(db: Database) -> None:
    snapshot = {
        "format": "linenloop-export",
        "version": 1,
        "customers": [
            "not-an-object",
            {"code": "A1", "name": "A", "kind": "hotel", "created_at": "2027-01-01"},
            {"code": "A1", "name": "Dup", "kind": "hotel", "created_at": "2027-01-01"},
        ],
    }
    with pytest.raises(PartialError) as excinfo:
        import_snapshot(db, "sam", snapshot)
    assert "customers[0]" in str(excinfo.value)
    assert [r["code"] for r in db.query("SELECT code FROM customers")] == ["A1"]


@pytest.mark.xfail(
    sys.platform == "win32",
    reason="POSIX file permissions not enforced on Windows",
    strict=False,
)
def test_export_and_import_files(tmp_path: Path, db: Database) -> None:
    import stat

    from linenloop.portability import read_import, write_export

    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    path = write_export(db, tmp_path / "export.json")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    other = Database(":memory:")
    other.migrate()
    try:
        assert read_import(other, "sam", path)["imported"]["customers"] == 1
    finally:
        other.close()
    with pytest.raises(EnvironmentError_):
        read_import(db, "sam", tmp_path / "missing.json")
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValidationError):
        read_import(db, "sam", bad)
    bad.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(ValidationError):
        read_import(db, "sam", bad)


def test_backup_refuses_overwrite_and_memory(tmp_path: Path, db: Database) -> None:

    with pytest.raises(EnvironmentError_):
        backup_database(db, tmp_path / "memory.db")
    source = Database(tmp_path / "plant.db")
    source.migrate()
    try:
        backup_database(source, tmp_path / "backup.db")
        with pytest.raises(EnvironmentError_):
            backup_database(source, tmp_path / "backup.db")
    finally:
        source.close()


def test_restore_refuses_missing_and_corrupt_backups(tmp_path: Path) -> None:

    with pytest.raises(EnvironmentError_):
        restore_database(tmp_path / "missing.db", tmp_path / "out.db")
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"this is not sqlite at all" * 100)
    with pytest.raises(EnvironmentError_):
        restore_database(corrupt, tmp_path / "out.db")
