"""Backup registry, verification, drills and retention."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop import backup_drills, backup_retention
from linenloop.db import Database
from linenloop.errors import ConflictError, EnvironmentError_, ValidationError
from linenloop.portability import backup_database, write_export


@pytest.fixture()
def file_db(tmp_path: Path):
    database = Database(tmp_path / "plant.db")
    database.migrate()
    make_customer(database)
    make_item(database)
    yield database
    database.close()


def _backup(db: Database, tmp_path: Path, name: str = "backup.db") -> Path:
    return backup_database(db, tmp_path / name)


def test_register_and_verify_backup(file_db: Database, tmp_path: Path) -> None:
    path = _backup(file_db, tmp_path)
    record = backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    assert record["status"] == "registered"
    assert record["size_bytes"] == path.stat().st_size
    assert len(str(record["sha256"])) == 64
    counts = json.loads(str(record["table_counts"]))
    assert counts["customers"] == 1
    assert counts["items"] == 1
    result = backup_drills.verify_backup(file_db, ACTOR, "BK-1")
    assert result["ok"] is True
    assert result["sha256_matches"] is True
    assert result["count_drift"] == []
    assert backup_drills.get_backup(file_db, "BK-1")["status"] == "verified"
    assert [row["code"] for row in backup_drills.list_backups(file_db, kind="backup")] == ["BK-1"]
    assert backup_drills.list_backups(file_db, status="failed") == []


def test_register_refuses_missing_and_duplicate(file_db: Database, tmp_path: Path) -> None:
    with pytest.raises(EnvironmentError_):
        backup_drills.register_backup(file_db, ACTOR, "BK-X", "backup", str(tmp_path / "nope.db"))
    path = _backup(file_db, tmp_path)
    backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    with pytest.raises(ConflictError):
        backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    with pytest.raises(ValidationError):
        backup_drills.register_backup(file_db, ACTOR, "BK-2", "tape", str(path))


def test_verify_detects_tampering_and_missing(file_db: Database, tmp_path: Path) -> None:
    path = _backup(file_db, tmp_path)
    backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    with path.open("ab") as handle:
        handle.write(b"tamper")
    result = backup_drills.verify_backup(file_db, ACTOR, "BK-1")
    assert result["ok"] is False
    assert result["sha256_matches"] is False
    assert backup_drills.get_backup(file_db, "BK-1")["status"] == "failed"
    path.unlink()
    gone = backup_drills.verify_backup(file_db, ACTOR, "BK-1")
    assert gone == {
        "code": "BK-1",
        "kind": "backup",
        "path": str(path),
        "ok": False,
        "error": "backup file is missing",
    }


def test_drill_restores_backup_and_export(file_db: Database, tmp_path: Path) -> None:
    path = _backup(file_db, tmp_path)
    backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    drill = backup_drills.run_drill(file_db, ACTOR, "DR-1", "BK-1", work_dir=str(tmp_path))
    assert drill["result"] == "pass"
    checks = json.loads(str(drill["checks"]))
    assert checks["verify_ok"] is True
    assert checks["restored"] is True
    assert checks["counts_match"] is True
    assert checks["rows_restored"] >= 2

    export_path = write_export(file_db, tmp_path / "export.json")
    backup_drills.register_backup(file_db, ACTOR, "EX-1", "export", str(export_path))
    export_drill = backup_drills.run_drill(file_db, ACTOR, "DR-2", "EX-1", work_dir=str(tmp_path))
    assert export_drill["result"] == "pass"
    assert [row["code"] for row in backup_drills.list_drills(file_db, "BK-1")] == ["DR-1"]


def test_drill_fails_on_tampered_backup(file_db: Database, tmp_path: Path) -> None:
    path = _backup(file_db, tmp_path)
    backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    with path.open("ab") as handle:
        handle.write(b"x")
    drill = backup_drills.run_drill(file_db, ACTOR, "DR-1", "BK-1", work_dir=str(tmp_path))
    assert drill["result"] == "fail"
    assert json.loads(str(drill["checks"]))["verify_ok"] is False
    status = backup_drills.drill_status(file_db, max_age_days=30)
    assert status["overdue"] is True
    assert status["last_successful_drill"] == ""


def test_drill_status_fresh_after_pass(file_db: Database, tmp_path: Path) -> None:
    path = _backup(file_db, tmp_path)
    backup_drills.register_backup(file_db, ACTOR, "BK-1", "backup", str(path))
    backup_drills.run_drill(file_db, ACTOR, "DR-1", "BK-1", work_dir=str(tmp_path))
    status = backup_drills.drill_status(file_db, max_age_days=30)
    assert status["overdue"] is False
    assert status["age_days"] == 0
    assert status["last_successful_backup"] == "BK-1"
    freshness = backup_retention.backup_freshness(file_db, max_age_days=2)
    assert freshness["stale"] is False
    assert freshness["latest_code"] == "BK-1"


def test_retention_plan_and_apply(file_db: Database, tmp_path: Path) -> None:
    # Four backups on four days in two ISO weeks; keep 2 daily/1 weekly.
    days = ["2027-01-04", "2027-01-05", "2027-01-06", "2027-01-11"]
    for index, day in enumerate(days, 1):
        path = _backup(file_db, tmp_path, f"backup-{index}.db")
        backup_drills.register_backup(
            file_db,
            ACTOR,
            f"BK-{index}",
            "backup",
            str(path),
            created_at=f"{day}T00:00:00+00:00",
        )
    plan = backup_retention.retention_plan(file_db, keep_daily=2, keep_weekly=1)
    # Newest overall (BK-4) plus newest of last 2 days with backups
    # (BK-4, BK-3); BK-1 and BK-2 are candidates.
    assert plan["keep"] == ["BK-3", "BK-4"]
    assert [row["code"] for row in plan["candidates"]] == ["BK-2", "BK-1"]
    assert plan["candidate_bytes"] > 0
    with pytest.raises(ValidationError):
        backup_retention.apply_retention(file_db, ACTOR, ["BK-1"], confirm=False)
    applied = backup_retention.apply_retention(file_db, ACTOR, ["BK-2", "BK-1"], confirm=True)
    assert applied["pruned"] == ["BK-2", "BK-1"]
    assert applied["freed_bytes"] > 0
    assert not (tmp_path / "backup-1.db").exists()
    assert backup_drills.get_backup(file_db, "BK-1")["status"] == "pruned"
    # Applying again is a no-op, and pruned backups leave the plan.
    again = backup_retention.apply_retention(file_db, ACTOR, ["BK-1"], confirm=True)
    assert again == {"pruned": [], "freed_bytes": 0}
    assert backup_retention.retention_plan(file_db, 2, 1)["candidates"] == []
    verified = backup_drills.verify_backup(file_db, ACTOR, "BK-1")
    assert verified["ok"] is False
    assert "pruned" in str(verified["error"])


def test_verify_all_sweep(file_db: Database, tmp_path: Path) -> None:
    good = _backup(file_db, tmp_path, "good.db")
    backup_drills.register_backup(file_db, ACTOR, "BK-GOOD", "backup", str(good))
    bad = _backup(file_db, tmp_path, "bad.db")
    backup_drills.register_backup(file_db, ACTOR, "BK-BAD", "backup", str(bad))
    with bad.open("ab") as handle:
        handle.write(b"x")
    sweep = backup_retention.verify_all(file_db, ACTOR)
    assert sweep["checked"] == 2
    assert sweep["passed"] == 1
    assert sweep["failed"] == ["BK-BAD"]
    assert sweep["ok"] is False
