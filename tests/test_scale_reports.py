"""Scale snapshots, growth, explain, and resilience checks."""

from __future__ import annotations

import json

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop import load_fixtures, resilience_checks, scale_reports
from linenloop.db import Database
from linenloop.errors import NotFoundError, ValidationError
from linenloop.health_resilience import resilience_health_checks


def test_snapshot_and_growth(db: Database) -> None:
    make_customer(db)
    first = scale_reports.take_snapshot(db, ACTOR, "S-1")
    assert first["db_bytes"] > 0
    counts = json.loads(str(first["counts"]))
    assert counts["customers"] == 1
    assert counts["items"] == 0
    make_item(db)
    make_customer(db, code="HTL-02", name="Second")
    scale_reports.take_snapshot(db, ACTOR, "S-2")
    growth = scale_reports.growth(db)
    assert growth["code"] == "S-2"
    assert growth["previous_code"] == "S-1"
    by_table = {entry["table"]: entry for entry in growth["tables"]}
    assert by_table["customers"]["before"] == 1
    assert by_table["customers"]["after"] == 2
    assert by_table["customers"]["delta"] == 1
    assert by_table["customers"]["delta_bps"] == 10000
    assert by_table["items"]["before"] == 0
    assert by_table["items"]["delta_bps"] is None
    assert growth["total_delta"] >= 2
    assert [row["code"] for row in scale_reports.list_snapshots(db)] == ["S-1", "S-2"]
    assert scale_reports.get_snapshot(db, "S-1")["code"] == "S-1"
    # Growth to the first snapshot compares against empty.
    first_growth = scale_reports.growth(db, "S-1")
    assert first_growth["previous_code"] == ""
    assert first_growth["total_before"] == 0


def test_growth_without_snapshots(db: Database) -> None:
    with pytest.raises(NotFoundError):
        scale_reports.growth(db)


def test_largest_tables_and_summary(db: Database) -> None:
    load_fixtures.generate(db, ACTOR, "LF-1", "small", seed=1)
    largest = scale_reports.largest_tables(db, limit=3)
    assert largest[0]["table"] == "pieces"
    assert largest[0]["rows"] == 100
    assert largest[0]["share_bps"] > 0
    summary = scale_reports.scale_summary(db)
    assert summary["total_rows"] >= 430
    assert summary["largest"][0]["table"] == "pieces"
    assert summary["latest_snapshot"] == ""
    scale_reports.take_snapshot(db, ACTOR, "S-1")
    assert scale_reports.scale_summary(db)["latest_snapshot"] == "S-1"


def test_index_coverage(db: Database) -> None:
    coverage = scale_reports.index_coverage(db)
    assert coverage["foreign_keys"] > 0
    assert coverage["gap_count"] == len(coverage["gaps"])
    assert 0 <= coverage["covered_bps"] <= 10000
    for gap in coverage["gaps"]:
        assert set(gap) == {"table", "column", "references"}


def test_explain_select_with_params(db: Database) -> None:
    make_customer(db)
    result = scale_reports.explain(
        db, "SELECT code, name FROM customers WHERE code = ?", ("HTL-01",)
    )
    assert result["plan"]
    assert result["ok"] is True
    assert result["warnings"] == []
    scan = scale_reports.explain(db, "SELECT name FROM customers WHERE name LIKE '%x%'")
    assert scan["ok"] is False
    assert any("scan" in warning for warning in scan["warnings"])


def test_explain_refuses_writes_and_multi_statement(db: Database) -> None:
    for sql in (
        "DELETE FROM customers",
        "SELECT 1; SELECT 2",
        "UPDATE customers SET name = 'x'",
        "WITH x AS (DELETE FROM customers RETURNING id) SELECT * FROM x",
        "PRAGMA integrity_check",
        "",
    ):
        with pytest.raises(ValidationError):
            scale_reports.explain(db, sql)
    row = db.query_one("SELECT COUNT(*) AS n FROM customers")
    assert row is not None and row["n"] == 0


def test_export_drift_clean_and_dirty(db: Database) -> None:
    drift = resilience_checks.export_drift(db)
    assert drift == {
        "unexported_tables": [],
        "missing_tables": [],
        "column_drift": [],
        "ok": True,
    }
    with db.write():
        db.execute("CREATE TABLE rogue_table (id INTEGER PRIMARY KEY, note TEXT)")
    dirty = resilience_checks.export_drift(db)
    assert dirty["unexported_tables"] == ["rogue_table"]
    assert dirty["ok"] is False
    check = resilience_checks.export_drift_check(db)
    assert check["status"] == "fail"
    assert "rogue_table" in check["detail"]


def test_resilience_checks_shape(db: Database) -> None:
    checks = resilience_checks.resilience_checks(db)
    names = [entry["name"] for entry in checks]
    assert names == [
        "export_spec_drift",
        "backup_freshness",
        "drill_recency",
        "maintenance_recency",
        "benchmark_regressions",
        "fragmentation",
        "wal_size",
        "fk_index_coverage",
        "audit_log_growth",
        "database_size",
    ]
    by_name = {entry["name"]: entry for entry in checks}
    assert by_name["export_spec_drift"]["status"] == "ok"
    # No backup or drill yet: both fail loudly rather than passing.
    assert by_name["backup_freshness"]["status"] == "fail"
    assert by_name["drill_recency"]["status"] == "fail"
    summary = resilience_checks.checks_summary(checks)
    assert summary["status"] == "fail"
    assert summary["fail"] == 2
    assert summary["ok"] + summary["warn"] + summary["fail"] == len(checks)


def test_health_resilience_adapter(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = resilience_health_checks(db, tables)
    names = [entry["name"] for entry in checks]
    assert "backup_records_failed" in names
    assert "drill_runs_failed_latest" in names
    assert "export_spec_drift" in names
    assert resilience_health_checks(db, set()) == []
