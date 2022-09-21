"""Finance CLI groups end to end."""

from __future__ import annotations

from conftest import Cli


def seed_chart(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    for code, name, kind, role in [
        ("1000", "Cash", "asset", "cash"),
        ("1100", "Receivables", "asset", "accounts_receivable"),
        ("4000", "Revenue", "revenue", "revenue"),
        ("5100", "Depreciation", "expense", "depreciation_expense"),
        ("1590", "Accumulated depreciation", "asset", "accumulated_depreciation"),
    ]:
        cli.ok("gl", "account-add", "--code", code, "--name", name, "--kind", kind)
        cli.ok("gl", "mapping-set", "--role", role, "--account", code)
    cli.ok("gl", "centre-add", "--code", "CC-NORTH", "--name", "North ops", "--plant", "NORTH")


def test_gl_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_chart(cli)
    cli.ok("gl", "mappings")
    assert "cash" in capsys.readouterr().out
    cli.ok(
        "gl",
        "entry-add",
        "--code",
        "JE-1",
        "--date",
        "2027-02-01",
        "--lines",
        "5100:debit:25.00:CC-NORTH,1000:credit:25.00",
        "--memo",
        "accrual",
    )
    cli.ok("gl", "entry-post", "JE-1")
    cli.ok("gl", "trial-balance", "--as-of", "2027-02-28")
    assert "5100" in capsys.readouterr().out
    cli.ok(
        "gl",
        "export",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--format",
        "csv",
    )
    assert "JE-1" in capsys.readouterr().out
    bad = cli(
        "gl",
        "entry-add",
        "--code",
        "JE-2",
        "--date",
        "2027-02-01",
        "--lines",
        "5100:debit:1.00,1000:credit:2.00",
    )
    assert bad != 0


def test_budget_asset_cashflow_period_cli(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_chart(cli)
    cli.ok(
        "budget",
        "add",
        "--code",
        "B-1",
        "--name",
        "Feb",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    cli.ok(
        "budget",
        "line",
        "B-1",
        "--centre",
        "CC-NORTH",
        "--category",
        "expense",
        "--amount",
        "100.00",
    )
    cli.ok("budget", "approve", "B-1")
    cli.ok("budget", "vs-actual", "B-1")
    assert "expense" in capsys.readouterr().out
    cli.ok(
        "asset",
        "add",
        "--code",
        "FA-1",
        "--name",
        "Press",
        "--kind",
        "other",
        "--acquired-on",
        "2027-01-01",
        "--cost",
        "1200.00",
        "--life-months",
        "12",
        "--plant",
        "NORTH",
        "--centre",
        "CC-NORTH",
    )
    cli.ok("asset", "depreciate", "--period", "2027-02")
    cli.ok("asset", "show", "FA-1")
    assert "FA-1" in capsys.readouterr().out
    cli.ok(
        "cashflow",
        "run",
        "--code",
        "CF-1",
        "--as-of",
        "2027-02-08",
        "--weeks",
        "4",
        "--opening",
        "500.00",
    )
    cli.ok("period", "add", "--code", "2027-02")
    assert cli("period", "checklist", "2027-02") == 1  # outstanding items
    assert cli("period", "close", "2027-02") != 0


def test_finance_cli_remaining_verbs(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    seed_chart(cli)
    cli.ok("gl", "accounts", "--kind", "asset")
    cli.ok("gl", "centres", "--plant", "NORTH")
    cli.ok(
        "gl",
        "entry-add",
        "--code",
        "JE-9",
        "--date",
        "2027-02-01",
        "--lines",
        "5100:debit:10.00,1000:credit:10.00",
    )
    cli.ok("gl", "entries", "--status", "draft")
    cli.ok("gl", "entry-show", "JE-9")
    cli.ok("gl", "entry-delete", "JE-9")
    cli.ok("gl", "generate", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
    cli.ok("gl", "post-drafts", "--period-start", "2027-02-01", "--period-end", "2027-02-28")
    cli.ok(
        "gl",
        "ledger",
        "--account",
        "5100",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    cli.ok("budget", "list")
    cli.ok("asset", "list")
    cli.ok("asset", "summary", "--as-of", "2027-02-28")
    cli.ok("cashflow", "list")
    cli.ok("period", "add", "--code", "2027-03")
    cli.ok("period", "list", "--status", "open")
    cli.ok("period", "item-add", "--item", "audit_pack", "--label", "Audit pack", "2027-03")
    cli.ok("period", "item-done", "--item", "audit_pack", "2027-03")
    capsys.readouterr()
