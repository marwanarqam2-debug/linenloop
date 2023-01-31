"""Data-platform CLI groups: reportdef, reportsched, dq, scd, auditx."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import Cli

DEFINITION = json.dumps(
    {
        "group_by": ["kind"],
        "measures": [{"column": "id", "agg": "count", "alias": "n"}],
    }
)


def _json_out(capsys: pytest.CaptureFixture[str]) -> Any:
    return json.loads(capsys.readouterr().out)


def test_reportdef_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    capsys.readouterr()
    assert cli("--json", "reportdef", "catalogue", "--dataset", "customers") == 0
    catalogue = _json_out(capsys)
    assert catalogue[0]["dataset"] == "customers"
    cli.ok(
        "reportdef",
        "add",
        "--code",
        "BY-KIND",
        "--name",
        "By kind",
        "--dataset",
        "customers",
        "--definition",
        DEFINITION,
    )
    capsys.readouterr()
    assert cli("--json", "reportdef", "show", "BY-KIND") == 0
    shown = _json_out(capsys)
    assert shown["definition"]["group_by"] == ["kind"]
    assert shown["version"] == 1
    assert cli("--json", "reportdef", "run", "BY-KIND") == 0
    result = _json_out(capsys)
    assert result["rows"] == [{"kind": "hotel", "n": 1}]
    assert result["totals"] == {"n": 1}
    cli.ok("reportdef", "clone", "BY-KIND", "--new-code", "BY-KIND-2")
    capsys.readouterr()
    assert cli("--json", "reportdef", "list") == 0
    assert [row["code"] for row in _json_out(capsys)] == ["BY-KIND", "BY-KIND-2"]
    cli.ok("reportdef", "retire", "BY-KIND-2")
    capsys.readouterr()
    # Retired reports refuse to run: exit 2 with a typed error.
    assert cli("reportdef", "run", "BY-KIND-2") == 2
    capsys.readouterr()
    # Injection through the definition JSON is refused the same way.
    bad = json.dumps({"filters": [{"column": "x; DROP TABLE customers", "op": "eq", "value": 1}]})
    assert (
        cli(
            "reportdef",
            "add",
            "--code",
            "BAD",
            "--name",
            "Bad",
            "--dataset",
            "customers",
            "--definition",
            bad,
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli(
            "reportdef",
            "add",
            "--code",
            "BAD2",
            "--name",
            "Bad",
            "--dataset",
            "customers",
            "--definition",
            "not json",
        )
        == 2
    )
    capsys.readouterr()


def test_reportdef_run_to_file_and_adhoc(
    cli: Cli, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    cli.add_customer()
    cli.ok(
        "reportdef",
        "add",
        "--code",
        "BY-KIND",
        "--name",
        "By kind",
        "--dataset",
        "customers",
        "--definition",
        DEFINITION,
    )
    capsys.readouterr()
    output = tmp_path / "by-kind.md"
    assert cli("reportdef", "run", "BY-KIND", "--format", "markdown", "--output", str(output)) == 0
    capsys.readouterr()
    assert "| hotel | 1 |" in output.read_text(encoding="utf-8")
    assert (
        cli("--json", "reportdef", "adhoc", "--dataset", "customers", "--definition", DEFINITION)
        == 0
    )
    assert _json_out(capsys)["rows"] == [{"kind": "hotel", "n": 1}]


def test_reportsched_flow(cli: Cli, capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    cli.add_customer()
    cli.ok(
        "reportdef",
        "add",
        "--code",
        "BY-KIND",
        "--name",
        "By kind",
        "--dataset",
        "customers",
        "--definition",
        DEFINITION,
    )
    cli.ok(
        "reportsched",
        "add",
        "--code",
        "S-1",
        "--definition",
        "BY-KIND",
        "--cadence",
        "daily",
        "--hour",
        "6",
        "--now",
        "2027-01-01T00:00:00",
    )
    capsys.readouterr()
    # Due is a negative answer (exit 1) while a schedule waits.
    assert cli("reportsched", "due", "--at", "2027-01-01T06:00:00") == 1
    capsys.readouterr()
    assert (
        cli(
            "reportsched",
            "run-due",
            "--output-dir",
            str(tmp_path),
            "--at",
            "2027-01-01T06:00:00",
        )
        == 0
    )
    capsys.readouterr()
    assert (tmp_path / "S-1-20270101T060000.csv").exists()
    assert cli("reportsched", "due", "--at", "2027-01-01T06:00:00") == 0
    capsys.readouterr()
    assert cli("--json", "reportsched", "history", "--definition", "BY-KIND") == 0
    history = _json_out(capsys)
    assert len(history) == 1
    assert history[0]["status"] == "ok"
    cli.ok("reportsched", "pause", "S-1")
    cli.ok("reportsched", "resume", "S-1", "--now", "2027-01-02T00:00:00")
    capsys.readouterr()
    assert cli("--json", "reportsched", "list", "--status", "active") == 0
    assert _json_out(capsys)[0]["next_run_at"] == "2027-01-02T06:00:00"


def test_dq_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer()
    cli.ok("dq", "seed")
    capsys.readouterr()
    assert cli("dq", "run-all") == 0
    capsys.readouterr()
    assert cli("--json", "dq", "score", "--table", "customers") == 0
    scores = _json_out(capsys)
    assert scores[0]["score_bps"] == 10000
    assert scores[0]["violations"] == 0
    cli.ok(
        "dq",
        "rule-add",
        "--code",
        "CREDIT-CAP",
        "--name",
        "Credit capped",
        "--kind",
        "range",
        "--table",
        "customers",
        "--column",
        "credit_limit_cents",
        "--params",
        json.dumps({"max": -1}),
    )
    capsys.readouterr()
    # The new rule fails on the seeded customer (credit limit 0 > -1).
    assert cli("dq", "run", "CREDIT-CAP") == 1
    capsys.readouterr()
    assert cli("--json", "dq", "quarantine") == 1  # open rows remain
    open_rows = _json_out(capsys)
    assert len(open_rows) == 1
    cli.ok("dq", "decide", str(open_rows[0]["id"]), "--status", "accepted")
    capsys.readouterr()
    assert cli("dq", "quarantine") == 0
    capsys.readouterr()
    assert cli("--json", "dq", "list", "--table", "customers") == 0
    codes = [row["code"] for row in _json_out(capsys)]
    assert "CREDIT-CAP" in codes and "DQ-CUST-DUP" in codes


def test_scd_and_auditx_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.add_customer(credit_limit="1000.00")
    cli.ok("scd", "capture", "--kind", "customer", "--effective-on", "2027-01-01")
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "scd",
            "as-of",
            "--kind",
            "customer",
            "--code",
            "HTL-01",
            "--attribute",
            "credit_limit_cents",
            "--on",
            "2027-01-15",
        )
        == 0
    )
    assert _json_out(capsys)["value"] == 100000
    # Before the first capture the answer is unknown: exit 1.
    assert (
        cli(
            "scd",
            "as-of",
            "--kind",
            "customer",
            "--code",
            "HTL-01",
            "--attribute",
            "status",
            "--on",
            "2026-01-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "scd",
            "reconstruct",
            "--kind",
            "customer",
            "--code",
            "HTL-01",
            "--on",
            "2027-01-15",
        )
        == 0
    )
    rebuilt = _json_out(capsys)
    assert rebuilt["complete"] is True
    assert rebuilt["attributes"]["kind"] == "hotel"
    assert (
        cli(
            "--json",
            "scd",
            "changes",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
            "--kind",
            "customer",
        )
        == 0
    )
    assert len(_json_out(capsys)) == 4
    assert (
        cli(
            "--json",
            "auditx",
            "activity",
            "--period-start",
            "2026-01-01",
            "--period-end",
            "2027-01-01",
            "--group-by",
            "actor",
        )
        == 0
    )
    activity = _json_out(capsys)
    assert activity[0]["key"] == "sam"
    assert activity[0]["actions"] >= 2
    assert cli(
        "auditx",
        "unusual",
        "--period-start",
        "2026-01-01",
        "--period-end",
        "2027-01-01",
    ) in (0, 1)
    capsys.readouterr()
    assert cli("--json", "auditx", "timeline", "--entity", "customer") == 0
    timeline = _json_out(capsys)
    assert timeline[0]["action"] == "customer.add"
