"""Factory CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli, table_names
from factory_seed import SECOND, factory_world
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_factory import factory_checks


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    factory_world(db)
    db.close()


def test_issue_paint_and_esd_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "factory",
        "issue-add",
        "--code",
        "ISS-1",
        "--worker",
        "W-1",
        "--garment",
        "G-P1",
        "--issued-on",
        "2027-03-01",
        "--due-back-on",
        "2027-03-08",
    )
    assert "status=issued" in capsys.readouterr().out
    # Overdue report is the negative answer once the date passes.
    assert cli("factory", "issue-overdue", "--as-of", "2027-03-10") == 1
    assert "days_overdue=2" in capsys.readouterr().out
    cli.ok("factory", "issue-return", "ISS-1", "--on", "2027-03-10")
    assert "garment_status=in_laundry" in capsys.readouterr().out
    # A paint batch over the class_1 ceiling fails at record time.
    assert (
        cli(
            "factory",
            "paint-add",
            "--code",
            "PB-1",
            "--plant",
            "PL-1",
            "--line",
            "LN-PAINT",
            "--garments",
            "40",
            "--particles",
            "40,101",
            "--washed-on",
            "2027-03-02",
        )
        == 1
    )
    assert "verdict=fail" in capsys.readouterr().out
    cli.ok("factory", "paint-validate", "PB-1", "--on", "2027-03-03", actor=SECOND)
    assert "status=rejected" in capsys.readouterr().out
    # ESD: untested garment is overdue; a passing test clears it.
    assert cli("factory", "esd-due", "--as-of", "2027-03-03") == 1
    capsys.readouterr()
    cli.ok(
        "factory",
        "esd-test-add",
        "--code",
        "ESD-1",
        "--garment",
        "G-E1",
        "--tested-on",
        "2027-03-03",
        "--resistance-ohms",
        "5000000",
    )
    assert "verdict=pass" in capsys.readouterr().out
    assert cli("--json", "factory", "esd-list", "--garment", "G-E1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["resistance_ohms"] == 5000000
    assert payload[0]["next_due_on"] == "2027-06-01"


def test_charge_audit_and_overview(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "factory",
        "esd-test-add",
        "--code",
        "ESD-1",
        "--garment",
        "G-E1",
        "--tested-on",
        "2027-03-02",
        "--resistance-ohms",
        "5000000",
    )
    capsys.readouterr()
    cli.ok(
        "factory",
        "charge-add",
        "--code",
        "CHG-1",
        "--plant",
        "PL-1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-14",
        "--pool-cents",
        "1000",
    )
    out = capsys.readouterr().out
    assert "direct_cents=378.00" in out
    assert "total_cents=388.00" in out
    # Draft charge run: overview is not ready (exit 1).
    assert cli("factory", "overview", "--as-of", "2027-03-10") == 1
    assert "ready=False" in capsys.readouterr().out
    # Same actor cannot finalise: unusable (exit 2).
    assert cli("factory", "charge-finalise", "CHG-1", "--on", "2027-03-15") == 2
    capsys.readouterr()
    cli.ok("factory", "charge-finalise", "CHG-1", "--on", "2027-03-15", actor=SECOND)
    capsys.readouterr()
    cli.ok("factory", "overview", "--as-of", "2027-03-15")
    assert "ready=True" in capsys.readouterr().out
    assert cli("--json", "factory", "charge-show", "CHG-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert sum(line["amount_cents"] for line in payload["lines"]) == 38800
    cli.ok("factory", "compliance", "--plant", "PL-1", "--as-of", "2027-03-15")
    assert "compliant=True" in capsys.readouterr().out


def test_unusable_input_exit_two(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Paint line without a zone class.
    assert (
        cli(
            "factory",
            "line-add",
            "--code",
            "LN-X",
            "--plant",
            "PL-1",
            "--name",
            "Booth",
            "--kind",
            "paint",
        )
        == 2
    )
    assert cli("factory", "garment-list", "--programme", "NOPE") == 0  # empty list answers
    capsys.readouterr()
    # Wrong-size issue is refused.
    assert (
        cli(
            "factory",
            "issue-add",
            "--code",
            "ISS-X",
            "--worker",
            "W-1",
            "--garment",
            "G-P2",
            "--issued-on",
            "2027-03-01",
            "--due-back-on",
            "2027-03-08",
        )
        == 2
    )
    capsys.readouterr()
    # No actor: mutations refuse.
    assert (
        cli(
            "factory",
            "plant-add",
            "--code",
            "PL-9",
            "--name",
            "Nowhere",
            "--kind",
            "component",
            actor=None,
        )
        == 2
    )


def test_health_factory_checks(db: Database) -> None:
    factory_world(db)
    checks = factory_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    # Corrupt a verdict the domain would never write; the doctor
    # must catch it. Raw update is the point of the test.
    db.execute(
        "INSERT INTO factory_esd_tests (code, garment_id, tested_on, resistance_ohms,"
        " min_ohms, max_ohms, verdict, next_due_on, tester, created_by, created_at)"
        " SELECT 'ESD-BAD', id, '2027-03-02', 5, 100000, 100000000, 'pass',"
        " '2027-05-31', 'sam', 'sam', '2027-03-02' FROM factory_garments"
        " WHERE code = 'G-E1'"
    )
    checks = factory_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "factory_esd_verdict" in failed


def test_export_spec_covers_factory_tables(db: Database) -> None:
    assert EXPORT_VERSION == 70
    factory_tables = {
        "factory_plants",
        "factory_lines",
        "factory_shifts",
        "factory_programmes",
        "factory_programme_items",
        "factory_workers",
        "factory_lockers",
        "factory_changeovers",
        "factory_garments",
        "factory_issues",
        "factory_paint_batches",
        "factory_paint_readings",
        "factory_esd_tests",
        "factory_repairs",
        "factory_charge_runs",
        "factory_charge_lines",
        "factory_audits",
        "factory_audit_sections",
    }
    assert factory_tables <= set(TABLES)
    for table in factory_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
