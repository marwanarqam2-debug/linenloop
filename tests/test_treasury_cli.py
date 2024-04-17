"""Treasury CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import Cli

HEADER = "settlement_ref,payment_ref,invoice_code,gross,fee,net,currency,settled_on"


def seed_invoice(cli: Cli) -> None:
    """INV-1 for 18.50, issued 2027-02-01, overdue by 2027-03-10."""
    cli.add_customer()
    cli.generate_invoice()
    cli.ok(
        "invoice",
        "line",
        "INV-1",
        "--description",
        "Service",
        "--quantity",
        "1",
        "--unit",
        "18.50",
    )
    cli.ok("invoice", "issue", "INV-1", "--on", "2027-02-01")
    assert cli("invoice", "mark-overdue", "--as-of", "2027-03-10") == 1


def test_bank_and_liquidity_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "treasury",
        "bank-add",
        "--code",
        "OPS",
        "--name",
        "Operating",
        "--bank",
        "Example Bank",
        "--tail",
        "1234",
        "--kind",
        "checking",
        "--currency",
        "USD",
        "--opening",
        "1000.00",
        "--overdraft",
        "0.00",
        "--minimum",
        "2000.00",
        "--opened-on",
        "2027-01-01",
    )
    capsys.readouterr()
    # Below the stated minimum: a negative answer, exit 1.
    assert cli("treasury", "cash-position", "--as-of", "2027-01-31") == 1
    out = capsys.readouterr().out
    assert "below_minimum" in out
    assert (
        cli(
            "treasury",
            "liquidity",
            "--as-of",
            "2027-03-01",
            "--weeks",
            "2",
            "--reserve",
            "500.00",
        )
        == 0
    )
    # Fractional cents are unusable input, exit 2.
    assert (
        cli(
            "treasury",
            "bank-movement",
            "--account",
            "OPS",
            "--kind",
            "receipt",
            "--amount",
            "1.005",
            "--value-on",
            "2027-01-10",
            "--reference",
            "x",
        )
        == 2
    )
    assert (
        cli(
            "treasury",
            "bank-movement",
            "--account",
            "OPS",
            "--kind",
            "receipt",
            "--amount",
            "1500.00",
            "--value-on",
            "2027-01-10",
            "--reference",
            "INV-9",
        )
        == 0
    )
    assert cli("treasury", "cash-position", "--as-of", "2027-01-31") == 0


def test_fx_cli_and_stale_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "treasury",
        "currency-add",
        "--code",
        "EUR",
        "--name",
        "Euro",
        "--minor-exponent",
        "2",
    )
    assert cli("treasury", "fx-stale", "--as-of", "2027-03-01", "--max-age-days", "30") == 1
    capsys.readouterr()
    cli.ok(
        "treasury",
        "fx-rate-add",
        "--currency",
        "EUR",
        "--effective-on",
        "2027-02-01",
        "--rate",
        "0.92",
        "--source",
        "desk",
    )
    assert cli("treasury", "fx-stale", "--as-of", "2027-02-15", "--max-age-days", "30") == 0
    capsys.readouterr()
    assert (
        cli(
            "treasury",
            "fx-convert",
            "--currency",
            "EUR",
            "--amount",
            "18.50",
            "--on",
            "2027-02-15",
        )
        == 0
    )
    assert "foreign_minor=1702" in capsys.readouterr().out
    # No rate in force before the effective date: exit 2, not par.
    assert (
        cli(
            "treasury",
            "fx-convert",
            "--currency",
            "EUR",
            "--amount",
            "18.50",
            "--on",
            "2027-01-15",
        )
        == 2
    )


def test_settlement_cli_partial_and_exceptions(
    cli: Cli, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    cli.ok(
        "treasury",
        "gateway-add",
        "--code",
        "GW-1",
        "--name",
        "Gateway",
        "--fee-bps",
        "290",
        "--fee-tolerance",
        "0.00",
    )
    path = tmp_path / "set.csv"
    path.write_text(
        HEADER + "\nS-1,ghost,,18.50,0.54,17.96,USD,2027-02-12\n"
        "S-2,ghost,,18.50,0.54,17.95,USD,2027-02-12\n",
        encoding="utf-8",
    )
    # One invalid row: partial import, exit 1, batch still recorded.
    assert (
        cli(
            "treasury",
            "settlement-import",
            "--code",
            "SET-1",
            "--gateway",
            "GW-1",
            str(path),
            "--base",
            str(tmp_path),
        )
        == 1
    )
    capsys.readouterr()
    assert cli("treasury", "settlement-match", "SET-1") == 1
    capsys.readouterr()
    assert cli("treasury", "settlement-exceptions", "SET-1") == 1
    out = capsys.readouterr().out
    assert "unknown_payment_ref" in out
    assert (
        cli(
            "treasury",
            "settlement-summary",
            "--period-start",
            "2027-02-01",
            "--period-end",
            "2027-02-28",
        )
        == 1
    )
    # Path escape is unusable input.
    assert (
        cli(
            "treasury",
            "settlement-import",
            "--code",
            "SET-2",
            "--gateway",
            "GW-1",
            "../set.csv",
            "--base",
            str(tmp_path),
        )
        == 2
    )


def test_dunning_promise_revenue_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_invoice(cli)
    cli.ok(
        "treasury",
        "dunning-policy-add",
        "--code",
        "STD",
        "--name",
        "Standard",
        "--steps",
        "1:reminder:7,8:second_notice:14:250",
    )
    capsys.readouterr()
    # Items created is the negative answer operators act on.
    assert cli("treasury", "dunning-preview", "--policy", "STD", "--as-of", "2027-03-10") == 1
    assert (
        cli(
            "treasury",
            "dunning-run",
            "--code",
            "RUN-1",
            "--policy",
            "STD",
            "--as-of",
            "2027-03-10",
        )
        == 1
    )
    capsys.readouterr()
    cli.ok(
        "treasury",
        "promise-add",
        "--code",
        "PR-1",
        "--invoice",
        "INV-1",
        "--amount",
        "18.50",
        "--promised-on",
        "2027-03-12",
        "--grace-days",
        "0",
        "--channel",
        "phone",
    )
    assert cli("treasury", "promise-evaluate", "--as-of", "2027-03-13") == 1
    capsys.readouterr()
    cli.ok(
        "treasury",
        "revenue-schedule-add",
        "--code",
        "REV-1",
        "--description",
        "Service",
        "--total",
        "18.50",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-03-31",
        "--method",
        "straight_line_months",
        "--invoice",
        "INV-1",
    )
    cli.ok("treasury", "revenue-activate", "REV-1")
    assert cli("treasury", "revenue-deferred", "--as-of", "2027-01-31") == 0
    assert (
        cli("treasury", "revenue-waterfall", "--as-of", "2027-02-15", "--months", "3") == 1
    )  # January line overdue pending
    cli.ok("treasury", "revenue-recognize", "REV-1", "--as-of", "2027-03-31")
    capsys.readouterr()
    assert cli("treasury", "revenue-schedule-show", "REV-1") == 0
    assert "deferred_cents=0.00" in capsys.readouterr().out


def test_treasury_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "treasury",
        "currency-add",
        "--code",
        "EUR",
        "--name",
        "Euro",
        "--minor-exponent",
        "2",
    )
    cli.ok(
        "treasury",
        "fx-rate-add",
        "--currency",
        "EUR",
        "--effective-on",
        "2027-02-01",
        "--rate",
        "0.92",
        "--source",
        "desk",
    )
    capsys.readouterr()
    status = cli("--json", "treasury", "fx-rate-on", "--currency", "EUR", "--on", "2027-02-15")
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rate"] == "0.92"
    assert payload["rate_numerator"] == 23
