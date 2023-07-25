"""Customer-success CLI groups and exit-code contract."""

from __future__ import annotations

import json

import pytest

from conftest import Cli


@pytest.fixture()
def seeded(cli: Cli) -> Cli:
    cli.add_customer()
    cli.add_item()
    cli.add_contract()
    cli.ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    cli.ok("contract", "activate", "C-1")
    return cli


def test_onboard_cli_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    cli.ok("onboard", "template-add", "--code", "STD", "--name", "Standard", "--kind", "hotel")
    cli.ok(
        "onboard",
        "task-add",
        "--template",
        "STD",
        "--seq",
        "10",
        "--title",
        "Survey",
        "--owner-role",
        "operations",
        "--due-offset-days",
        "-7",
        "--gate",
    )
    cli.ok(
        "onboard",
        "task-add",
        "--template",
        "STD",
        "--seq",
        "20",
        "--title",
        "Welcome",
        "--due-offset-days",
        "0",
    )
    cli.ok(
        "onboard",
        "plan-start",
        "--code",
        "OB-1",
        "--customer",
        "HTL-01",
        "--starts",
        "2027-02-01",
        "--owners",
        "success=sam,operations=pat",
    )
    # Not ready yet: exit 1, and overdue report also exits 1.
    assert cli("onboard", "readiness", "--plan", "OB-1", "--as-of", "2027-02-01") == 1
    assert cli("onboard", "overdue", "--as-of", "2027-02-01") == 1
    cli.ok("onboard", "task-done", "--plan", "OB-1", "--seq", "10", "--on", "2027-01-30")
    cli.ok("onboard", "task-skip", "--plan", "OB-1", "--seq", "20", "--on", "2027-02-01")
    assert cli("onboard", "readiness", "--plan", "OB-1", "--as-of", "2027-02-01") == 0
    cli.ok("onboard", "plan-complete", "OB-1")
    assert cli("onboard", "template-show", "NOPE") == 2
    assert (
        cli(
            "onboard",
            "plan-start",
            "--code",
            "OB-2",
            "--customer",
            "HTL-01",
            "--starts",
            "2027-02-01",
            "--owners",
            "bogus",
        )
        == 2
    )
    out = capsys.readouterr().out
    assert "OB-1" in out


def test_health_score_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok(
        "health-score",
        "config-add",
        "--code",
        "CFG-1",
        "--name",
        "Balanced",
        "--otif",
        "3000",
        "--complaints",
        "2000",
        "--payment",
        "2000",
        "--usage",
        "1500",
        "--engagement",
        "1500",
    )
    assert (
        seeded(
            "health-score",
            "config-add",
            "--code",
            "CFG-2",
            "--name",
            "Bad",
            "--otif",
            "1",
            "--complaints",
            "1",
            "--payment",
            "1",
            "--usage",
            "1",
            "--engagement",
            "1",
        )
        == 2
    )
    seeded.ok(
        "health-score",
        "explain",
        "--customer",
        "HTL-01",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--config",
        "CFG-1",
    )
    seeded.ok(
        "health-score",
        "snapshot",
        "--code",
        "HS-1",
        "--customer",
        "HTL-01",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    seeded.ok("health-score", "show", "HS-1")
    seeded.ok("health-score", "trend", "--customer", "HTL-01")
    seeded.ok("health-score", "fleet")
    seeded.ok("health-score", "config-retire", "CFG-1")
    out = capsys.readouterr().out
    assert "HS-1" in out


def test_churn_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok("churn", "rules")
    # No primary contact and no deliveries: medium risk, stored.
    status = seeded(
        "churn", "assess", "--customer", "HTL-01", "--code", "CH-1", "--as-of", "2027-03-01"
    )
    assert status in (0, 1)
    seeded.ok("churn", "show", "CH-1")
    assert seeded("churn", "watchlist", "--min-band", "low") == 1
    assert seeded("churn", "watchlist", "--min-band", "critical") == 0
    seeded("churn", "movement", "--customer", "HTL-01")
    assert seeded("churn", "assess", "--customer", "NOPE") == 2
    out = capsys.readouterr().out
    assert "contract_ending_30" in out


def test_whitespace_and_qbr_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    # Peer hotels renting towels create a gap for HTL-01.
    seeded.ok(
        "item",
        "add",
        "--code",
        "TWL-B",
        "--name",
        "Towel",
        "--category",
        "towel",
        "--rental",
        "1.20",
        "--replacement",
        "9.00",
    )
    for index in (2, 3, 4):
        seeded.add_customer(f"HTL-0{index}", f"Hotel {index}")
        seeded.add_contract(f"C-{index}", f"HTL-0{index}")
        seeded.ok("contract", "line", f"C-{index}", "--item", "SHT-Q", "--par", "100")
        seeded.ok("contract", "line", f"C-{index}", "--item", "TWL-B", "--par", "100")
        seeded.ok("contract", "activate", f"C-{index}")
    assert seeded("whitespace", "gaps", "--customer", "HTL-01") == 1
    seeded.ok("whitespace", "matrix", "--kind", "hotel")
    assert seeded("whitespace", "opportunities", "--kind", "hotel") == 1
    seeded.ok("qbr", "preview", "--customer", "HTL-01", "--quarter", "2027-Q1")
    seeded.ok(
        "qbr",
        "generate",
        "--code",
        "QBR-1",
        "--customer",
        "HTL-01",
        "--quarter",
        "2027-Q1",
        "--format",
        "json",
    )
    assert (
        seeded(
            "qbr",
            "generate",
            "--code",
            "QBR-2",
            "--customer",
            "HTL-01",
            "--quarter",
            "2027-Q1",
            "--format",
            "json",
        )
        == 2
    )
    seeded.ok("qbr", "show", "QBR-1")
    seeded.ok("qbr", "list", "--customer", "HTL-01")
    assert seeded("qbr", "preview", "--customer", "HTL-01", "--quarter", "2027-Q9") == 2
    out = capsys.readouterr().out
    assert "towel" in out


def test_reference_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    cli.ok(
        "reference",
        "add",
        "--code",
        "REF-1",
        "--customer",
        "HTL-01",
        "--consent",
        "granted",
        "--consent-on",
        "2027-01-05",
        "--consent-expires",
        "2027-12-31",
    )
    cli.ok("reference", "show", "REF-1")
    assert cli("reference", "eligibility", "REF-1", "--on", "2027-02-01") == 0
    cli.ok(
        "reference",
        "visit-request",
        "--code",
        "V-1",
        "--reference",
        "REF-1",
        "--requested-on",
        "2027-02-01",
        "--prospect-name",
        "Prospect Hotels",
    )
    cli.ok("reference", "visit-schedule", "V-1", "--on", "2027-02-10")
    cli.ok(
        "reference",
        "visit-complete",
        "V-1",
        "--feedback-score",
        "5",
        "--feedback",
        "Spotless",
        "--outcome",
        "won",
        "--on",
        "2027-02-10",
    )
    cli.ok("reference", "feedback", "--reference", "REF-1")
    cli.ok("reference", "consent", "REF-1", "--status", "withdrawn")
    assert cli("reference", "eligibility", "REF-1", "--on", "2027-03-01") == 1
    assert (
        cli(
            "reference",
            "visit-request",
            "--code",
            "V-2",
            "--reference",
            "REF-1",
            "--requested-on",
            "2027-03-01",
            "--prospect-name",
            "Other Hotels",
        )
        == 2
    )
    out = capsys.readouterr().out
    assert "REF-1" in out


def test_success_json_output(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    assert seeded("--json", "churn", "rules") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["rule"] == "contract_ending_30"
    assert seeded(
        "--json",
        "health-score",
        "explain",
        "--customer",
        "HTL-01",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    ) in (0, 1)
    payload = json.loads(capsys.readouterr().out)
    assert set(payload["components"]) == {"otif", "complaints", "payment", "usage", "engagement"}
