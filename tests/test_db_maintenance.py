"""Maintenance ops, index inventory, sizes and recommendations."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop import db_maintenance
from linenloop.db import Database
from linenloop.errors import ConflictError, EnvironmentError_, ValidationError


@pytest.fixture()
def file_db(tmp_path: Path):
    database = Database(tmp_path / "plant.db")
    database.migrate()
    make_customer(database)
    make_item(database)
    yield database
    database.close()


def test_analyse_records_run(db: Database) -> None:
    run = db_maintenance.analyse(db, ACTOR, "M-1")
    assert run["op"] == "analyse"
    assert run["actor"] == ACTOR
    assert json.loads(str(run["detail"]))["stat_rows"] > 0
    assert db_maintenance.get_run(db, "M-1")["code"] == "M-1"
    assert [row["code"] for row in db_maintenance.list_runs(db, op="analyse")] == ["M-1"]
    with pytest.raises(ConflictError):
        db_maintenance.analyse(db, ACTOR, "M-1")
    with pytest.raises(ValidationError):
        db_maintenance.list_runs(db, op="defrag")


def test_vacuum_and_vacuum_into(file_db: Database, tmp_path: Path) -> None:
    run = db_maintenance.vacuum(file_db, ACTOR, "M-VAC")
    assert run["op"] == "vacuum"
    detail = json.loads(str(run["detail"]))
    assert detail["freelist_after"] == 0
    assert run["after_bytes"] > 0
    copy = tmp_path / "copy.db"
    into = db_maintenance.vacuum_into(file_db, ACTOR, "M-INTO", str(copy))
    assert copy.exists()
    assert json.loads(str(into["detail"]))["copy_bytes"] == copy.stat().st_size
    with pytest.raises(EnvironmentError_):
        db_maintenance.vacuum_into(file_db, ACTOR, "M-INTO-2", str(copy))


def test_vacuum_refuses_memory(db: Database) -> None:
    with pytest.raises(EnvironmentError_):
        db_maintenance.vacuum(db, ACTOR, "M-MEM")


def test_integrity_report_and_recorded_op(db: Database) -> None:
    report = db_maintenance.integrity_report(db)
    assert report == {
        "integrity_check": "ok",
        "quick_check": "ok",
        "foreign_key_violations": 0,
        "violations": [],
        "ok": True,
    }
    run = db_maintenance.integrity(db, ACTOR, "M-INT")
    assert run["ok"] is True
    assert run["integrity_check"] == "ok"


def test_checkpoint(file_db: Database) -> None:
    run = db_maintenance.checkpoint(file_db, ACTOR, "M-CKPT", mode="truncate")
    detail = json.loads(str(run["detail"]))
    assert detail["mode"] == "truncate"
    assert detail["wal_bytes_after"] == 0
    with pytest.raises(ValidationError):
        db_maintenance.checkpoint(file_db, ACTOR, "M-CKPT-2", mode="explode")


def test_index_inventory_and_redundancy(db: Database) -> None:
    inventory = db_maintenance.index_inventory(db)
    names = {entry["name"] for entry in inventory}
    assert "idx_backup_records_created" in names
    backup_index = next(e for e in inventory if e["name"] == "idx_backup_records_created")
    assert backup_index["table"] == "backup_records"
    assert backup_index["columns"] == ["created_at", "kind"]
    assert backup_index["unique"] is False
    # A prefix index on the same table is redundant; a unique one is not.
    with db.write():
        db.execute("CREATE INDEX idx_test_prefix ON backup_records(created_at)")
        db.execute("CREATE UNIQUE INDEX idx_test_unique ON backup_records(path)")
    redundant = db_maintenance.redundant_indexes(db)
    flagged = {entry["name"]: entry["covered_by"] for entry in redundant}
    assert flagged.get("idx_test_prefix") == "idx_backup_records_created"
    assert "idx_test_unique" not in flagged


def test_table_sizes(db: Database) -> None:
    make_customer(db)
    sizes = db_maintenance.table_sizes(db)
    by_table = {entry["table"]: entry for entry in sizes}
    assert by_table["customers"]["rows"] == 1
    assert by_table["customers"]["bytes"] > 0
    assert by_table["customers"]["method"] in {"dbstat", "row_share_estimate"}
    assert sizes == sorted(sizes, key=lambda e: (-int(e["bytes"]), str(e["table"])))


def test_recommendations_and_summary(db: Database) -> None:
    advice = db_maintenance.recommendations(db)
    kinds = {entry["kind"] for entry in advice}
    # No ANALYZE has run on a fresh database, so that advice appears.
    assert "analyse" in kinds
    db_maintenance.analyse(db, ACTOR, "M-1")
    advice_after = db_maintenance.recommendations(db)
    assert "analyse" not in {entry["kind"] for entry in advice_after}
    summary = db_maintenance.maintenance_summary(db)
    assert summary["db_bytes"] > 0
    assert summary["fragmentation_bps"] >= 0
    assert summary["last_ops"]["analyse"]["code"] == "M-1"
    assert summary["last_ops"]["vacuum"] is None
    assert summary["tables"] > 50
