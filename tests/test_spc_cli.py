"""SPC CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_spc import spc_checks
from spc_seed import (
    SECOND,
    bias_study,
    capability_study,
    closed_audit,
    draft_scorecard,
    msa_study,
    ncr_set,
    spc_world,
)


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    spc_world(db)
    db.close()


def test_chart_flow_and_signal_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "spc",
        "subgroup-add",
        "--chart",
        "CH-1",
        "--taken-on",
        "2027-02-10",
        "--readings",
        "9900,9950,10000,10050,10100",
    )
    # Mean 10150 is beyond the frozen UCL of 10105: negative answer.
    assert (
        cli(
            "spc",
            "subgroup-add",
            "--chart",
            "CH-1",
            "--taken-on",
            "2027-02-11",
            "--readings",
            "10150,10150,10150,10150,10150",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "signal_count=1" in out
    cli.ok("spc", "chart-list", "--status", "active")
    assert "CH-1" in capsys.readouterr().out
    assert cli("--json", "spc", "chart-show", "CH-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ucl_milli"] == 10105
    assert payload["signals"][0]["rule"] == "rule1_beyond_3sigma"


def test_capability_and_msa_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "spc",
        "capability-add",
        "--code",
        "CAP-1",
        "--name",
        "Alkalinity",
        "--chart",
        "CH-1",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-05",
        "--studied-on",
        "2027-02-07",
    )
    # Same actor cannot approve: unusable (exit 2).
    assert cli("spc", "capability-approve", "CAP-1", "--on", "2027-02-08") == 2
    capsys.readouterr()
    cli.ok("spc", "capability-approve", "CAP-1", "--on", "2027-02-08", actor=SECOND)
    # Off-centre readings: answered, but not capable (exit 1).
    assert (
        cli(
            "spc",
            "capability-add",
            "--code",
            "CAP-X",
            "--name",
            "Off centre",
            "--process",
            "WASH-1",
            "--lsl-milli",
            "9000",
            "--usl-milli",
            "11000",
            "--studied-on",
            "2027-02-07",
            "--readings",
            "10800,10900,11000,11100,11200",
        )
        == 1
    )
    assert "verdict=not_capable" in capsys.readouterr().out
    cli.ok(
        "spc",
        "msa-add",
        "--code",
        "MSA-1",
        "--name",
        "R&R",
        "--gauge",
        "G-1",
        "--characteristic",
        "alkalinity",
        "--studied-on",
        "2027-02-10",
        "--tolerance-milli",
        "2000",
    )
    for part, base in ((1, 9000), (2, 10000), (3, 11000)):
        for operator, offset in (("OP-A", 0), ("OP-B", 40)):
            for trial, jitter in ((1, -10), (2, 0), (3, 10)):
                cli.ok(
                    "spc",
                    "msa-reading-add",
                    "--study",
                    "MSA-1",
                    "--part",
                    str(part),
                    "--operator",
                    operator,
                    "--trial",
                    str(trial),
                    "--value-milli",
                    str(base + offset + jitter),
                )
    cli.ok("spc", "msa-analyse", "MSA-1", "--on", "2027-02-11")
    assert "grr_bps=300" in capsys.readouterr().out
    cli.ok("spc", "msa-approve", "MSA-1", "--on", "2027-02-12", actor=SECOND)


def test_supplier_and_ncr_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    closed_audit(db)
    ncr_set(db)
    db.close()
    capsys.readouterr()
    cli.ok(
        "spc",
        "scorecard-add",
        "--code",
        "SC-1",
        "--supplier",
        "SUP-01",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-03-31",
        "--lots-received",
        "100",
        "--lots-rejected",
        "2",
        "--units-received",
        "50000",
        "--defects",
        "100",
        "--deliveries",
        "40",
        "--deliveries-on-time",
        "38",
        "--audit",
        "AUD-1",
        "--cost-cents",
        "250000",
    )
    assert "composite_bps=9635" in capsys.readouterr().out
    assert cli("spc", "scorecard-finalise", "SC-1", "--on", "2027-04-05") == 2
    capsys.readouterr()
    cli.ok("spc", "scorecard-finalise", "SC-1", "--on", "2027-04-05", actor=SECOND)
    cli.ok(
        "spc",
        "ncr-pareto",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-03-31",
    )
    out = capsys.readouterr().out
    assert "staining" in out
    assert "share_bps=6000" in out
    cli.ok("spc", "overview", "--as-of", "2027-03-15")
    assert "ready=True" in capsys.readouterr().out
    # A year on, calibration has lapsed and NCRs are past due.
    assert cli("spc", "overview", "--as-of", "2028-02-01") == 1
    assert "ready=False" in capsys.readouterr().out
    assert cli("spc", "cal-due", "--as-of", "2028-02-01") == 1
    capsys.readouterr()


def test_unusable_input_exit_two(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "spc",
            "gauge-add",
            "--code",
            "G-BAD",
            "--name",
            "Coarse",
            "--kind",
            "ruler",
            "--serial-no",
            "SN-1",
            "--resolution-milli",
            "500",
            "--tolerance-milli",
            "2000",
        )
        == 2
    )
    assert cli("spc", "chart-show", "NOPE") == 2
    assert (
        cli(
            "spc",
            "subgroup-add",
            "--chart",
            "CH-1",
            "--taken-on",
            "2027-02-10",
            "--readings",
            "10000,10010",
        )
        == 2
    )
    capsys.readouterr()
    # No actor: mutations refuse.
    assert (
        cli(
            "spc",
            "ncr-add",
            "--code",
            "NCR-9",
            "--source",
            "process",
            "--category",
            "staining",
            "--opened-on",
            "2027-03-01",
            "--owner",
            "sam",
            "--process",
            "WASH-1",
            actor=None,
        )
        == 2
    )


def test_health_spc_checks(db: Database) -> None:
    spc_world(db)
    capability_study(db)
    msa_study(db)
    bias_study(db)
    closed_audit(db)
    draft_scorecard(db)
    ncr_set(db)
    checks = spc_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    names = {check["name"] for check in checks if check["status"] == "warn"}
    assert "spc_scorecards_draft" in names
    assert "spc_ncrs_open" in names
    # Corrupt a frozen limit the domain would never write; the
    # doctor must catch it. Raw update is the point of the test.
    db.execute("UPDATE spc_charts SET ucl_milli = ucl_milli + 1 WHERE code = 'CH-1'")
    checks = spc_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "spc_chart_frozen_limits" in failed
    db.execute("UPDATE spc_charts SET ucl_milli = ucl_milli - 1 WHERE code = 'CH-1'")
    db.execute("UPDATE spc_scorecards SET composite_bps = composite_bps + 1")
    checks = spc_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "spc_scorecard_arithmetic" in failed


def test_export_spec_covers_spc_tables(db: Database) -> None:
    assert EXPORT_VERSION == 67
    spc_tables = {
        "spc_gauges",
        "spc_calibrations",
        "spc_charts",
        "spc_subgroups",
        "spc_subgroup_readings",
        "spc_signals",
        "spc_capability_studies",
        "spc_capability_readings",
        "spc_msa_studies",
        "spc_msa_readings",
        "spc_bias_studies",
        "spc_bias_readings",
        "spc_supplier_audits",
        "spc_audit_sections",
        "spc_scorecards",
        "spc_ncrs",
    }
    assert spc_tables <= set(TABLES)
    for table in spc_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
