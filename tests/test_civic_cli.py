"""Civic CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from civic_seed import (
    SECOND,
    active_calloff,
    breached_period,
    civic_world,
    disclosure_pack,
    evaluated_lot,
)
from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_civic import civic_checks


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    civic_world(db)
    db.close()


def test_framework_calloff_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "civic",
        "calloff-add",
        "--code",
        "CO-1",
        "--framework",
        "FW-1",
        "--title",
        "Council flat linen",
        "--service-kind",
        "rental",
        "--starts-on",
        "2027-04-01",
        "--ends-on",
        "2028-03-31",
        "--value-cents",
        "1200001",
        "--budget",
        "BY-2027",
    )
    cli.ok(
        "civic",
        "calloff-line-add",
        "--calloff",
        "CO-1",
        "--item",
        "SHEET",
        "--quantity",
        "1000",
        "--unit-price-cents",
        "800",
    )
    cli.ok(
        "civic",
        "calloff-line-add",
        "--calloff",
        "CO-1",
        "--item",
        "TOWEL",
        "--quantity",
        "1",
        "--unit-price-cents",
        "400001",
    )
    cli.ok("civic", "calloff-move", "CO-1", "--kind", "activate", "--on", "2027-04-01")
    capsys.readouterr()
    cli.ok("civic", "framework-list", "--status", "active")
    out = capsys.readouterr().out
    assert "committed_cents=12000.01" in out
    assert "headroom_cents=487999.99" in out
    cli.ok(
        "civic",
        "calloff-move",
        "CO-1",
        "--kind",
        "deliver",
        "--amount-cents",
        "1200001",
        "--on",
        "2027-12-01",
    )
    cli.ok("civic", "calloff-show", "CO-1")
    assert "status=completed" in capsys.readouterr().out


def test_housing_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "civic",
        "void-add",
        "--code",
        "VOID-1",
        "--programme",
        "HP-1",
        "--property",
        "PROP-1",
        "--void-on",
        "2027-04-03",
    )
    cli.ok("civic", "void-move", "VOID-1", "--kind", "start", "--on", "2027-04-05")
    cli.ok("civic", "void-move", "VOID-1", "--kind", "ready", "--on", "2027-04-13")
    cli.ok(
        "civic",
        "pack-issue",
        "--code",
        "PACK-1",
        "--programme",
        "HP-1",
        "--property",
        "PROP-2",
        "--tenancy",
        "TEN-1",
        "--issued-on",
        "2027-04-10",
        "--items",
        "24",
    )
    capsys.readouterr()
    assert cli("--json", "civic", "programme-show", "HP-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["charged_cents"] == 45_000 + 12_500
    assert payload["voids_completed"] == 1
    assert payload["packs_issued"] == 1


def test_procurement_award_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    evaluated_lot(db)
    db.close()
    capsys.readouterr()
    # Same actor created the lot: award is unusable (exit 2).
    assert cli("civic", "lot-award", "LOT-1", "--bid", "BID-B", "--on", "2027-06-10") == 2
    capsys.readouterr()
    cli.ok(
        "civic",
        "lot-award",
        "LOT-1",
        "--bid",
        "BID-B",
        "--on",
        "2027-06-10",
        actor=SECOND,
    )
    out = capsys.readouterr().out
    assert "status=awarded" in out
    assert "saving_cents=5000.00" in out


def test_kpi_breach_exit_and_credit_decide(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # 970/1000 against a 9800 target: answered, but breached.
    assert (
        cli(
            "civic",
            "kpi-record",
            "--code",
            "KP-2027-04",
            "--kpi",
            "KPI-OT",
            "--period-start",
            "2027-04-01",
            "--period-end",
            "2027-04-30",
            "--numerator",
            "970",
            "--denominator",
            "1000",
            "--period-charge-cents",
            "800000",
            "--recorded-on",
            "2027-05-05",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "measured_bps=9700" in out
    assert "credit_cents=100.00" in out
    assert "breached=True" in out
    # Overview is not ready while the credit is undecided.
    assert cli("civic", "overview", "--as-of", "2027-05-06") == 1
    capsys.readouterr()
    cli.ok(
        "civic",
        "credit-decide",
        "KP-2027-04",
        "--decision",
        "credited",
        "--on",
        "2027-05-10",
        actor=SECOND,
    )
    cli.ok("civic", "credit-list", "--status", "credited")
    assert cli("civic", "overview", "--as-of", "2027-05-11") == 0
    assert "ready=True" in capsys.readouterr().out


def test_disclosure_and_budget_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    disclosure_pack(db)
    db.close()
    capsys.readouterr()
    cli.ok("civic", "disclosure-list", "--status", "review")
    assert "release_bps=6667" in capsys.readouterr().out
    cli.ok(
        "civic",
        "disclosure-move",
        "FOI-1",
        "--kind",
        "released",
        "--on",
        "2027-04-25",
        actor=SECOND,
    )
    cli.ok(
        "civic",
        "budget-spend-add",
        "--code",
        "SP-1",
        "--budget",
        "BY-2027",
        "--category",
        "laundry",
        "--kind",
        "commitment",
        "--amount-cents",
        "1200001",
        "--entry-on",
        "2027-04-01",
        "--reference",
        "CO-1",
        "--framework",
        "FW-1",
    )
    capsys.readouterr()
    assert cli("--json", "civic", "budget-report", "BY-2027") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["allocated_cents"] == 10_000_001
    assert payload["committed_cents"] == 1_200_001
    assert payload["forecast_cents"] == 1_200_001


def test_unusable_input_exit_two(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "civic",
            "framework-add",
            "--code",
            "FW-X",
            "--name",
            "X",
            "--authority",
            "CNCL-01",
            "--authority-kind",
            "council",
            "--starts-on",
            "2027-04-01",
            "--ends-on",
            "2031-03-31",
            "--ceiling-cents",
            "0",
        )
        == 2
    )
    assert cli("civic", "calloff-show", "NOPE") == 2
    assert (
        cli(
            "civic",
            "lot-add",
            "--code",
            "LOT-X",
            "--name",
            "X",
            "--authority",
            "CNCL-01",
            "--category",
            "laundry",
            "--estimated-cents",
            "1000000",
            "--price-weight-bps",
            "6000",
            "--quality-weight-bps",
            "3000",
            "--closes-on",
            "2027-05-31",
        )
        == 2
    )
    capsys.readouterr()
    # No actor: mutations refuse.
    assert (
        cli(
            "civic",
            "void-add",
            "--code",
            "VOID-1",
            "--programme",
            "HP-1",
            "--property",
            "PROP-1",
            "--void-on",
            "2027-04-03",
            actor=None,
        )
        == 2
    )


def test_health_civic_checks(db: Database) -> None:
    civic_world(db)
    active_calloff(db)
    evaluated_lot(db)
    breached_period(db)
    disclosure_pack(db)
    checks = civic_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    names = {check["name"] for check in checks if check["status"] == "warn"}
    assert "civic_credits_undecided" in names
    assert "civic_lots_evaluating" in names
    # Corrupt totals the domain would never write; the doctor must
    # catch them. Raw updates are the point of the test.
    db.execute("UPDATE civic_frameworks SET committed_cents = committed_cents + 1")
    checks = civic_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "civic_framework_committed" in failed
    db.execute("UPDATE civic_frameworks SET committed_cents = committed_cents - 1")
    db.execute(
        "UPDATE civic_budget_allocations SET allocated_cents = allocated_cents + 1"
        " WHERE category = 'laundry'"
    )
    checks = civic_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "civic_budget_allocation_sums" in failed
    db.execute(
        "UPDATE civic_budget_allocations SET allocated_cents = allocated_cents - 1"
        " WHERE category = 'laundry'"
    )
    db.execute("UPDATE civic_disclosures SET released_pages = released_pages + 1")
    checks = civic_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "civic_disclosure_pages" in failed


def test_export_spec_covers_civic_tables(db: Database) -> None:
    assert EXPORT_VERSION == 73
    civic_tables = {
        "civic_budget_years",
        "civic_frameworks",
        "civic_calloffs",
        "civic_calloff_lines",
        "civic_housing_programmes",
        "civic_voids",
        "civic_tenancy_packs",
        "civic_lots",
        "civic_bids",
        "civic_kpis",
        "civic_kpi_periods",
        "civic_disclosures",
        "civic_disclosure_items",
        "civic_budget_allocations",
        "civic_spend_entries",
    }
    assert civic_tables <= set(TABLES)
    for table in civic_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
