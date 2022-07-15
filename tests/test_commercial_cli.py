"""Commercial command groups end to end."""

from __future__ import annotations

from conftest import Cli


def test_commercial_cli(cli: Cli) -> None:
    cli.add_customer()
    cli.add_site()
    cli.ok("tax", "add-jurisdiction", "--code", "EG-VAT", "--name", "Egypt VAT")
    cli.ok(
        "tax",
        "set-rate",
        "--jurisdiction",
        "EG-VAT",
        "--rate-bps",
        "1400",
        "--effective-from",
        "2026-01-01",
    )
    cli.ok(
        "tax",
        "assign-site",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--jurisdiction",
        "EG-VAT",
        "--effective-from",
        "2026-01-01",
    )
    cli.ok("tax", "site-rate", "--customer", "HTL-01", "--site", "north", "--on", "2027-01-01")
    cli.ok("tax", "list")
    cli.ok("tax", "rates", "--jurisdiction", "EG-VAT")
    cli.ok(
        "deposit",
        "receive",
        "--code",
        "DEP-1",
        "--customer",
        "HTL-01",
        "--amount",
        "500.00",
        "--received-on",
        "2027-01-01",
    )
    cli.ok("deposit", "list")
    cli.ok("deposit", "show", "DEP-1")
    cli.ok("deposit", "position")
    cli.ok(
        "statement",
        "generate",
        "--code",
        "STMT-1",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    cli.ok("statement", "list")
    cli.ok(
        "claim",
        "open",
        "--code",
        "CLM-1",
        "--customer",
        "HTL-01",
        "--kind",
        "loss",
        "--amount",
        "100.00",
        "--opened-on",
        "2027-01-05",
    )
    cli.ok("claim", "list")
    cli.ok("claim", "ageing")
    cli.ok("credit", "behaviour", "--customer", "HTL-01")
    cli.ok("credit", "assess", "--code", "CR-1", "--customer", "HTL-01", "--on", "2027-02-01")
    cli.ok("credit", "latest", "--customer", "HTL-01")
    cli.ok("escalation", "add-index", "--code", "CPI", "--name", "Consumer prices")
    cli.ok(
        "escalation",
        "record-value",
        "--index",
        "CPI",
        "--period",
        "2027-01",
        "--value-milli",
        "100000",
    )
    cli.ok("escalation", "list")
