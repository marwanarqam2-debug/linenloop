"""Snapshot manifests, restore plans and verified restore."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop import pitr
from linenloop.db import Database
from linenloop.errors import EnvironmentError_, PartialError, ValidationError
from linenloop.portability import export_snapshot, write_export


def test_manifest_and_verify(db: Database) -> None:
    make_customer(db)
    make_item(db)
    snapshot = export_snapshot(db)
    manifest = pitr.snapshot_manifest(snapshot, exported_at="2027-01-01T00:00:00+00:00")
    assert manifest["format"] == "linenloop-export"
    assert manifest["table_counts"]["customers"] == 1
    assert manifest["total_rows"] == sum(manifest["table_counts"].values())
    assert len(str(manifest["sha256"])) == 64
    assert pitr.verify_manifest(snapshot, manifest)["ok"] is True
    tampered = json.loads(json.dumps(snapshot))
    tampered["customers"][0]["name"] = "Changed"
    result = pitr.verify_manifest(tampered, manifest)
    assert result["ok"] is False
    assert result["sha256_matches"] is False
    assert result["counts_match"] is True
    with pytest.raises(ValidationError):
        pitr.snapshot_manifest({"format": "other", "version": 1})
    with pytest.raises(ValidationError):
        pitr.snapshot_manifest({"format": "linenloop-export", "version": 9999})


def test_manifest_defaults_to_last_audit_moment(db: Database) -> None:
    make_customer(db)
    snapshot = export_snapshot(db)
    manifest = pitr.snapshot_manifest(snapshot)
    stamps = [row["created_at"] for row in snapshot["audit_log"]]
    assert manifest["exported_at"] == max(stamps)


def test_restore_plan_groups_and_classifies(db: Database) -> None:
    make_customer(db)
    snapshot = export_snapshot(db)
    snapshot_at = pitr.snapshot_manifest(snapshot)["exported_at"]
    # Work after the snapshot: a coded create (replayable candidate)
    # plus a manual entry with thin detail, inserted raw because the
    # domain will not fabricate a delete/import audit row on demand.
    make_item(db)
    # Pin post-snapshot audit rows to a known moment: wall-clock
    # seconds could otherwise tie with the snapshot timestamp.
    last_snapshot_id = max(row["id"] for row in snapshot["audit_log"])
    with db.write():
        db.execute(
            "UPDATE audit_log SET created_at = '2998-06-01T00:00:00+00:00' WHERE id > ?",
            (last_snapshot_id,),
        )
        db.execute(
            "INSERT INTO audit_log (actor, action, entity, entity_id, detail, created_at)"
            " VALUES (?, 'data.import', 'database', NULL, '{}', ?)",
            (ACTOR, "2999-01-01T00:00:00+00:00"),
        )
    plan = pitr.build_restore_plan(db, snapshot, as_of="2999-06-01", snapshot_at=snapshot_at)
    assert plan["total_entries"] >= 2
    assert plan["replayable"] >= 1
    assert plan["manual"] >= 1
    by_action = {(g["entity"], g["action"]): g for g in plan["groups"]}
    assert by_action[("database", "data.import")]["manual"] == 1
    assert "not a row image" in plan["note"]
    # as_of before the snapshot is refused, not silently empty.
    with pytest.raises(ValidationError):
        pitr.build_restore_plan(db, snapshot, as_of="2000-01-01", snapshot_at=snapshot_at)
    # A window ending at the snapshot contains nothing to replay.
    empty = pitr.build_restore_plan(db, snapshot, as_of=snapshot_at, snapshot_at=snapshot_at)
    assert empty["total_entries"] == 0
    assert empty["groups"] == []


def test_classify_entry() -> None:
    assert pitr.classify_entry("customer.add", {"code": "HTL-01"}) == "replayable"
    assert pitr.classify_entry("customer.add", {}) == "manual"
    assert pitr.classify_entry("customer.delete", {"code": "HTL-01"}) == "manual"
    assert pitr.classify_entry("data.import", {"code": "X"}) == "manual"
    assert pitr.classify_entry("invoice.generate", {"code": "INV-1"}) == "replayable"


def test_restore_to_fresh_target(db: Database, tmp_path: Path) -> None:
    make_customer(db)
    make_item(db)
    snapshot = export_snapshot(db)
    target = tmp_path / "restored.db"
    result = pitr.restore_to(str(target), snapshot, ACTOR)
    assert result["verified"] is True
    assert result["foreign_key_violations"] == 0
    assert result["imported"]["customers"] == 1
    restored = Database(target)
    try:
        row = restored.query_one("SELECT code, name FROM customers")
        assert row == {"code": "HTL-01", "name": "Harbour Hotel"}
    finally:
        restored.close()
    # Existing target refuses without the explicit overwrite flag.
    with pytest.raises(EnvironmentError_):
        pitr.restore_to(str(target), snapshot, ACTOR)
    again = pitr.restore_to(str(target), snapshot, ACTOR, overwrite=True)
    assert again["verified"] is True


def test_restore_failure_removes_partial_target(db: Database, tmp_path: Path) -> None:
    make_customer(db)
    snapshot = export_snapshot(db)
    broken = json.loads(json.dumps(snapshot))
    broken["customers"][0]["kind"] = None  # NOT NULL violation on import
    target = tmp_path / "broken.db"
    with pytest.raises(PartialError):
        pitr.restore_to(str(target), broken, ACTOR)
    assert not target.exists()


def test_read_snapshot_file(db: Database, tmp_path: Path) -> None:
    make_customer(db)
    path = write_export(db, tmp_path / "export.json")
    snapshot = pitr.read_snapshot_file(str(path))
    assert snapshot["customers"][0]["code"] == "HTL-01"
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValidationError):
        pitr.read_snapshot_file(str(bad))
    with pytest.raises(EnvironmentError_):
        pitr.read_snapshot_file(str(tmp_path / "missing.json"))


def test_write_manifest_never_overwrites(db: Database, tmp_path: Path) -> None:
    make_customer(db)
    snapshot = export_snapshot(db)
    path = tmp_path / "manifest.json"
    written = pitr.write_manifest(snapshot, str(path))
    assert written["manifest_path"] == str(path)
    recorded = json.loads(path.read_text(encoding="utf-8"))
    assert pitr.verify_manifest(snapshot, recorded)["ok"] is True
    with pytest.raises(EnvironmentError_):
        pitr.write_manifest(snapshot, str(path))
