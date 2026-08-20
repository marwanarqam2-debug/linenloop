"""Agri CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from agri_seed import SECOND, agri_world, draft_peak_plan, failed_audit
from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_agri import agri_checks


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    agri_world(db)
    db.close()


def test_cohort_issue_flow_and_second_person_exit(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "agri",
        "issue-add",
        "--code",
        "ISS-1",
        "--cohort",
        "COH-HARVEST",
        "--garment",
        "overalls",
        "--quantity",
        "180",
        "--unit-price-cents",
        "2500",
        "--issued-on",
        "2027-06-01",
        "--replacement-bps",
        "8000",
    )
    cli.ok(
        "agri",
        "issue-return",
        "ISS-1",
        "--returned-quantity",
        "170",
        "--lost-quantity",
        "10",
        "--on",
        "2027-09-28",
    )
    out = capsys.readouterr().out
    assert "lost_charge_cents=200.00" in out
    # Same actor cannot write off the loss: unusable (exit 2).
    assert cli("agri", "issue-close", "ISS-1", "--on", "2027-09-29") == 2
    capsys.readouterr()
    cli.ok("agri", "issue-close", "ISS-1", "--on", "2027-09-29", actor=SECOND)
    cli.ok("agri", "issue-list", "--cohort", "COH-HARVEST", "--status", "closed")
    assert "ISS-1" in capsys.readouterr().out


def test_hygiene_demand_and_audit_exits(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("agri", "demand-check", "PRG-HC", "--on", "2027-03-01", "--days", "6")
    out = capsys.readouterr().out
    assert "pieces=480" in out
    assert "compliant=True" in out
    # Outside the programme term: answered, but not compliant.
    assert cli("agri", "demand-check", "PRG-HC", "--on", "2028-03-01") == 1
    capsys.readouterr()
    # 17/20 = 8500 bps against a 9000 threshold: negative answer.
    assert (
        cli(
            "agri",
            "audit-record",
            "--code",
            "AUD-1",
            "--programme",
            "PRG-HC",
            "--audited-on",
            "2027-03-01",
            "--checks-total",
            "20",
            "--checks-passed",
            "17",
            "--corrective-due-on",
            "2027-03-15",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "result=fail" in out
    assert "status=corrective" in out
    cli.ok(
        "agri",
        "audit-close",
        "AUD-1",
        "--on",
        "2027-03-10",
        "--note",
        "extra change station fitted",
        actor=SECOND,
    )


def test_peak_soil_accommodation_and_overview_exits(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    db = Database(cli.path)
    draft_peak_plan(db)
    failed_audit(db)
    db.close()
    capsys.readouterr()
    # Overview: corrective audit + draft plan outstanding.
    assert cli("agri", "overview", "--as-of", "2027-06-20") == 1
    capsys.readouterr()
    # Approved with a shortfall: negative answer.
    assert cli("agri", "plan-approve", "PEAK-1", "--on", "2027-06-15", actor=SECOND) == 1
    out = capsys.readouterr().out
    assert "shortfall_pieces=100006" in out
    cli.ok(
        "agri",
        "charge-add",
        "--code",
        "SOIL-1",
        "--site",
        "SITE-PACK",
        "--name",
        "Harvest soil",
        "--surcharge-bps",
        "1250",
    )
    cli.ok(
        "agri",
        "charge-line-add",
        "--charge",
        "SOIL-1",
        "--grade",
        "heavy",
        "--pieces",
        "57",
        "--rate-cents",
        "333",
    )
    cli.ok("agri", "charge-assess", "SOIL-1", "--on", "2027-08-01")
    assert (
        cli("agri", "charge-decide", "SOIL-1", "--decision", "approved", "--on", "2027-08-02") == 2
    )
    capsys.readouterr()
    cli.ok(
        "agri",
        "charge-decide",
        "SOIL-1",
        "--decision",
        "approved",
        "--on",
        "2027-08-02",
        actor=SECOND,
    )
    cli.ok(
        "agri",
        "block-add",
        "--code",
        "BLK-1",
        "--site",
        "SITE-PACK",
        "--name",
        "Harvest hostel",
        "--beds",
        "60",
        "--unit-price-cents",
        "180",
        "--starts-on",
        "2027-06-01",
        "--ends-on",
        "2027-09-30",
        "--sets-per-bed",
        "2",
        "--changes-per-week",
        "2",
    )
    cli.ok("agri", "block-status", "BLK-1", "--status", "active")
    cli.ok(
        "agri",
        "block-week-add",
        "--block",
        "BLK-1",
        "--week-start",
        "2027-06-07",
        "--occupied-beds",
        "50",
    )
    out = capsys.readouterr().out
    assert "charge_cents=360.00" in out


def test_export_spec_health_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert EXPORT_VERSION == 70
    for table in (
        "agri_holdings",
        "agri_sites",
        "agri_cohorts",
        "agri_garment_issues",
        "agri_hygiene_programmes",
        "agri_hygiene_audits",
        "agri_peak_plans",
        "agri_peak_lines",
        "agri_soil_charges",
        "agri_soil_lines",
        "agri_accommodation_blocks",
        "agri_accommodation_weeks",
    ):
        assert table in TABLES
    db = Database(cli.path)
    checks = agri_checks(db, table_names(db))
    db.close()
    assert checks
    assert all(check["status"] != "fail" for check in checks)
    capsys.readouterr()
    assert cli("--json", "agri", "plan-show", "NOPE") == 2
    capsys.readouterr()
    cli.ok("agri", "holding-list", "--status", "active")
    assert "HLD-1" in capsys.readouterr().out
    # JSON rendering of a nested show.
    db = Database(cli.path)
    draft_peak_plan(db)
    db.close()
    assert cli("--json", "agri", "plan-show", "PEAK-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "PEAK-1"
    assert len(payload["lines"]) == 3
