"""Capital CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from capital_seed import SECOND, breached_test, capital_world, finalised_pack, funded_batch
from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_capital import capital_checks


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    capital_world(db)
    db.close()


def test_insurance_flow_and_cover_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # 90% indemnity after excess: answered, but not fully covered.
    assert (
        cli(
            "capital",
            "cover-check",
            "--customer",
            "HTL-01",
            "--amount-cents",
            "400000",
            "--on",
            "2027-02-01",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "covered_cents=3510.00" in out
    assert "fully_covered=False" in out
    cli.ok(
        "capital",
        "claim-file",
        "--code",
        "CLM-1",
        "--customer",
        "HTL-01",
        "--invoice",
        "INV-900",
        "--loss-cents",
        "400000",
        "--filed-on",
        "2027-02-01",
    )
    cli.ok("capital", "claim-assess", "CLM-1", "--on", "2027-02-05")
    # Same actor cannot approve: unusable (exit 2).
    assert (
        cli("capital", "claim-decide", "CLM-1", "--decision", "approved", "--on", "2027-02-06") == 2
    )
    capsys.readouterr()
    cli.ok(
        "capital",
        "claim-decide",
        "CLM-1",
        "--decision",
        "approved",
        "--on",
        "2027-02-06",
        actor=SECOND,
    )
    cli.ok("capital", "claim-pay", "CLM-1", "--paid-cents", "351000", "--on", "2027-02-10")
    cli.ok("capital", "claim-recovery", "CLM-1", "--amount-cents", "100000", "--on", "2027-03-01")
    cli.ok("capital", "claim-close", "CLM-1", "--on", "2027-03-20")
    cli.ok("capital", "claim-list", "--status", "closed")
    assert "CLM-1" in capsys.readouterr().out


def test_factoring_settlement_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    funded_batch(db)
    db.close()
    for invoice, amount in (("INV-A", "100001"), ("INV-B", "200002"), ("INV-C", "100000")):
        cli.ok(
            "capital",
            "batch-collect",
            "--batch",
            "FB-1",
            "--invoice",
            invoice,
            "--amount-cents",
            amount,
            "--on",
            "2027-03-15",
        )
    capsys.readouterr()
    # Recourse shortfall leaves a repayment: negative answer.
    assert cli("capital", "batch-settle", "FB-1", "--on", "2027-04-02", actor=SECOND) == 1
    out = capsys.readouterr().out
    assert "repayment_cents=890.02" in out
    assert "status=settled" in out
    cli.ok("capital", "batch-list", "--status", "settled")


def test_covenant_breach_waiver_and_overview_exit(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "capital",
            "covenant-test",
            "--code",
            "TST-1",
            "--covenant",
            "COV-LEV",
            "--period-end",
            "2027-03-31",
            "--numerator-cents",
            "7600000",
            "--denominator-cents",
            "2000000",
            "--tested-on",
            "2027-04-10",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "result=fail" in out
    assert "headroom_bps=-3000" in out
    assert cli("capital", "overview", "--as-of", "2027-04-15") == 1
    capsys.readouterr()
    cli.ok(
        "capital",
        "waiver-request",
        "--code",
        "WAV-1",
        "--test",
        "TST-1",
        "--reason",
        "seasonal",
        "--requested-on",
        "2027-04-15",
        "--expires-on",
        "2027-09-30",
    )
    cli.ok(
        "capital",
        "waiver-decide",
        "WAV-1",
        "--decision",
        "approved",
        "--on",
        "2027-04-20",
        actor=SECOND,
    )
    assert cli("capital", "overview", "--as-of", "2027-04-21") == 0
    assert "ready=True" in capsys.readouterr().out


def test_pack_flow_and_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "capital",
        "pack-create",
        "--code",
        "PACK-Q1",
        "--name",
        "Q1 investor pack",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-03-31",
        "--as-of",
        "2027-03-31",
    )
    cli.ok(
        "capital",
        "pack-line-add",
        "--pack",
        "PACK-Q1",
        "--kind",
        "revenue",
        "--customer",
        "HTL-01",
        "--invoice",
        "REV-1",
        "--amount-cents",
        "1500000",
    )
    cli.ok(
        "capital",
        "pack-line-add",
        "--pack",
        "PACK-Q1",
        "--kind",
        "receivable",
        "--customer",
        "HTL-01",
        "--invoice",
        "INV-A",
        "--amount-cents",
        "700000",
        "--due-on",
        "2027-04-15",
    )
    cli.ok("capital", "pack-finalise", "PACK-Q1", "--on", "2027-04-05")
    capsys.readouterr()
    assert cli("--json", "capital", "pack-show", "PACK-Q1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["revenue_cents"] == 1_500_000
    assert payload["receivables_cents"] == 700_000
    assert payload["concentration_bps"] == 10_000
    assert payload["status"] == "finalised"


def test_unusable_input_exit_two(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "capital",
            "policy-add",
            "--code",
            "POL-X",
            "--name",
            "X",
            "--insurer",
            "Insurer",
            "--starts-on",
            "2027-01-01",
            "--ends-on",
            "2027-12-31",
            "--indemnity-bps",
            "10001",
            "--aggregate-limit-cents",
            "1000000",
        )
        == 2
    )
    assert cli("capital", "batch-show", "NOPE") == 2
    assert (
        cli("capital", "facility-move", "FAC-1", "--kind", "draw", "--amount-cents", "99999999")
        == 2
    )
    capsys.readouterr()
    # No actor: mutations refuse.
    assert (
        cli(
            "capital",
            "claim-file",
            "--code",
            "CLM-1",
            "--customer",
            "HTL-01",
            "--invoice",
            "INV-1",
            "--loss-cents",
            "1000",
            "--filed-on",
            "2027-02-01",
            actor=None,
        )
        == 2
    )


def test_health_capital_checks(db: Database) -> None:
    capital_world(db)
    funded_batch(db)
    breached_test(db)
    finalised_pack(db)
    checks = capital_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    names = {check["name"] for check in checks if check["status"] == "warn"}
    assert "capital_unwaived_breaches" in names
    # Corrupt a pack total the domain would never write; the doctor
    # must catch it. Raw update is the point of the test.
    db.execute("UPDATE capital_packs SET receivables_cents = receivables_cents + 1")
    checks = capital_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "capital_pack_reconciliation" in failed
    db.execute("UPDATE capital_packs SET receivables_cents = receivables_cents - 1")
    db.execute(
        "UPDATE capital_factor_lines SET advance_cents = advance_cents + 1"
        " WHERE invoice_code = 'INV-A'"
    )
    checks = capital_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "capital_batch_apportionment" in failed


def test_export_spec_covers_capital_tables(db: Database) -> None:
    assert EXPORT_VERSION == 72
    capital_tables = {
        "capital_policies",
        "capital_insured_limits",
        "capital_claims",
        "capital_factor_batches",
        "capital_factor_lines",
        "capital_facilities",
        "capital_covenants",
        "capital_covenant_tests",
        "capital_waivers",
        "capital_packs",
        "capital_pack_lines",
        "capital_pack_customers",
    }
    assert capital_tables <= set(TABLES)
    for table in capital_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
