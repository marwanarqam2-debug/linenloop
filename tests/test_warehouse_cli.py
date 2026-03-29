"""Warehouse CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import hashlib
import json

import pytest

from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import TABLES
from linenloop.health_warehouse import warehouse_checks
from warehouse_seed import EXPECTED_CSV, SECOND, warehouse_world


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    warehouse_world(db)
    db.close()


def test_export_flow_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("warehouse", "run-execute", "--code", "RUN-1", "--job", "EXP-CUST", "--on", "2027-02-02")
    out = capsys.readouterr().out
    assert "status=succeeded" in out and "row_count=2" in out
    assert "payload" not in out
    assert cli("--json", "warehouse", "run-render", "RUN-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["payload"] == EXPECTED_CSV
    assert payload["checksum"] == hashlib.sha256(EXPECTED_CSV.encode()).hexdigest()
    assert payload["byte_count"] == len(EXPECTED_CSV.encode())
    cli.ok("warehouse", "job-show", "EXP-CUST")
    assert "customer_code" in capsys.readouterr().out
    cli.ok("warehouse", "target-list", "--status", "active")
    assert "WH-1" in capsys.readouterr().out
    # Unusable input is exit 2, not a traceback.
    assert (
        cli("warehouse", "run-execute", "--code", "RUN-X", "--job", "NOPE", "--on", "2027-02-02")
        == 2
    )
    capsys.readouterr()


def test_failed_run_and_retry_exit_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "warehouse",
        "job-add",
        "--code",
        "EXP-BAD",
        "--name",
        "Broken",
        "--target",
        "WH-1",
        "--dataset",
        "customers",
        "--owner",
        "DATA-TEAM",
        "--max-retries",
        "1",
    )
    cli.ok(
        "warehouse",
        "job-column-add",
        "--job",
        "EXP-BAD",
        "--source",
        "kind",
        "--target",
        "kind_code",
        "--target-type",
        "integer",
        "--coercion",
        "parse_int",
    )
    cli.ok("warehouse", "job-status", "EXP-BAD", "--status", "active")
    assert (
        cli(
            "warehouse", "run-execute", "--code", "RUN-B1", "--job", "EXP-BAD", "--on", "2027-02-02"
        )
        == 1
    )
    assert "status=failed" in capsys.readouterr().out
    assert (
        cli(
            "warehouse", "run-retry", "--code", "RUN-B2", "--failed", "RUN-B1", "--on", "2027-02-03"
        )
        == 1
    )
    capsys.readouterr()
    # Retry budget exhausted: unusable.
    assert (
        cli(
            "warehouse", "run-retry", "--code", "RUN-B3", "--failed", "RUN-B2", "--on", "2027-02-04"
        )
        == 2
    )
    capsys.readouterr()
    cli.ok("warehouse", "run-list", "--status", "failed")
    assert "RUN-B1" in capsys.readouterr().out


def test_semantic_and_contract_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli("--json", "warehouse", "metric-evaluate", "MET-CREDIT", "--dimension", "DIM-KIND") == 0
    )
    rows = json.loads(capsys.readouterr().out)
    assert [(row["group_value"], row["value"]) for row in rows] == [
        ("hospital", 250000),
        ("hotel", 500000),
    ]
    cli.ok(
        "warehouse",
        "usage-record",
        "--metric",
        "MET-CREDIT",
        "--consumer",
        "BI-TEAM",
        "--used-on",
        "2027-02-10",
        "--queries",
        "40",
    )
    assert "usage_queries=40" in capsys.readouterr().out
    cli.ok("warehouse", "usage-top", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
    assert "MET-CREDIT" in capsys.readouterr().out
    # Breaking draft: compatibility check is the negative answer.
    cli.ok("warehouse", "version-add", "--code", "VER-2", "--contract", "CON-1", "--major", "2")
    cli.ok(
        "warehouse",
        "version-column-add",
        "--version",
        "VER-2",
        "--column",
        "customer_code",
        "--column-type",
        "text",
        "--not-null",
        "--key",
    )
    assert cli("warehouse", "version-compatibility", "VER-2") == 1
    assert "compatibility=breaking" in capsys.readouterr().out
    # Same actor cannot publish: exit 2; second person can.
    assert cli("warehouse", "version-publish", "VER-2", "--on", "2027-03-01") == 2
    capsys.readouterr()
    cli.ok("warehouse", "version-publish", "VER-2", "--on", "2027-03-01", actor=SECOND)
    capsys.readouterr()
    # SLA breach exits 1 and opens breaches to move.
    assert (
        cli(
            "warehouse",
            "contract-evaluate",
            "CON-1",
            "--checked-at",
            "2027-03-02T08:00",
            "--last-delivery-at",
            "2027-02-27T08:00",
            "--rows-expected",
            "1000",
            "--rows-received",
            "1000",
        )
        == 1
    )
    assert "verdict=breach" in capsys.readouterr().out
    cli.ok("warehouse", "breach-list", "--status", "open")
    assert "compatibility" in capsys.readouterr().out
    # Overview is not ready with open breaches.
    assert cli("warehouse", "overview", "--as-of", "2027-03-02") == 1
    assert "ready=False" in capsys.readouterr().out


def test_overview_ready_and_health_and_export_spec(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("warehouse", "run-execute", "--code", "RUN-1", "--job", "EXP-CUST", "--on", "2027-02-02")
    capsys.readouterr()
    cli.ok("warehouse", "overview", "--as-of", "2027-02-10")
    out = capsys.readouterr().out
    assert "ready=True" in out and "rows_shipped_in_window=2" in out
    db = Database(cli.path)
    checks = warehouse_checks(db, table_names(db))
    assert checks
    assert all(check["status"] in ("ok", "warn") for check in checks), checks
    # Corrupt the ledger by hand: doctor must fail the run check.
    db.execute("UPDATE warehouse_runs SET byte_count = byte_count + 1 WHERE code = 'RUN-1'")
    checks = warehouse_checks(db, table_names(db))
    failed = [check for check in checks if check["status"] == "fail"]
    assert [check["name"] for check in failed] == ["warehouse_run_ledger"]
    # Export spec covers every warehouse table, columns matching schema.
    warehouse_tables = {name for name in table_names(db) if name.startswith("warehouse_")}
    assert warehouse_tables <= set(TABLES)
    for table in sorted(warehouse_tables):
        pragma = db.query(f"PRAGMA table_info({table})")
        assert tuple(row["name"] for row in pragma) == TABLES[table], table
    db.close()
