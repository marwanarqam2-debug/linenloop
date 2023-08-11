"""CLI groups risk/bcp/insurance/audit-mgmt/compliance-cal, exit codes."""

from __future__ import annotations

import hashlib
import json

import pytest

from conftest import Cli

HASH = hashlib.sha256(b"evidence").hexdigest()


def add_risk(cli: Cli, code: str = "R-1") -> None:
    cli.ok(
        "risk",
        "add",
        "--code",
        code,
        "--title",
        "Boiler failure",
        "--category",
        "operational",
        "--inherent-likelihood",
        "4",
        "--inherent-impact",
        "5",
        "--residual-likelihood",
        "2",
        "--residual-impact",
        "5",
        "--identified-on",
        "2027-01-05",
        "--review-due-on",
        "2027-04-05",
    )


def test_risk_group_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    add_risk(cli)
    cli.ok("risk", "show", "R-1")
    out = capsys.readouterr().out
    assert "residual_score=10" in out
    cli.ok("risk", "appetite", "--category", "operational", "--max-residual-score", "9")
    assert cli("risk", "breaches") == 1
    assert cli("risk", "status", "R-1", "--status", "closed") == 2
    cli.ok("risk", "status", "R-1", "--status", "accepted")
    cli.ok(
        "risk",
        "control-add",
        "--code",
        "CTL-1",
        "--risk",
        "R-1",
        "--kind",
        "preventive",
        "--description",
        "Quarterly service",
    )
    assert (
        cli("risk", "control-test", "CTL-1", "--result", "fail", "--tested-on", "2027-02-01") == 1
    )
    assert cli("risk", "control-health", "--as-of", "2027-02-02") == 1
    cli.ok("risk", "heatmap")
    cli.ok("risk", "list", "--status", "accepted")


def test_risk_heatmap_extreme_exit_1(cli: Cli) -> None:
    cli.ok(
        "risk",
        "add",
        "--code",
        "R-X",
        "--title",
        "Fire",
        "--category",
        "safety",
        "--inherent-likelihood",
        "5",
        "--inherent-impact",
        "5",
        "--residual-likelihood",
        "5",
        "--residual-impact",
        "5",
        "--identified-on",
        "2027-01-05",
        "--review-due-on",
        "2027-04-05",
    )
    assert cli("risk", "heatmap") == 1
    assert cli("risk", "currency", "--as-of", "2027-05-01") == 1
    cli.ok(
        "risk",
        "review",
        "--code",
        "REV-1",
        "--risk",
        "R-X",
        "--reviewed-on",
        "2027-05-01",
        "--outcome",
        "escalated",
        "--next-review-on",
        "2027-08-01",
    )
    cli.ok("risk", "currency", "--as-of", "2027-05-02", "--within-days", "30")


def test_bcp_group_flow(cli: Cli) -> None:
    cli.ok(
        "bcp",
        "add",
        "--code",
        "BCP-1",
        "--title",
        "Wash recovery",
        "--process",
        "washing",
        "--rto-minutes",
        "480",
        "--review-due-on",
        "2027-12-01",
        "--recovery-strategy",
        "Divert to sister plant",
    )
    cli.ok("bcp", "status", "BCP-1", "--status", "active")
    assert cli("bcp", "currency", "--as-of", "2027-03-01") == 1  # never exercised
    cli.ok(
        "bcp",
        "dependency-add",
        "--code",
        "DEP-1",
        "--plan",
        "BCP-1",
        "--kind",
        "utility",
        "--name",
        "Water",
        "--criticality",
        "critical",
    )
    assert cli("bcp", "dependency-risks") == 1
    cli.ok(
        "bcp",
        "exercise-schedule",
        "--code",
        "EX-1",
        "--plan",
        "BCP-1",
        "--kind",
        "tabletop",
        "--scheduled-on",
        "2027-02-01",
    )
    assert (
        cli(
            "bcp", "exercise-conduct", "EX-1", "--conducted-on", "2027-02-01", "--result", "partial"
        )
        == 1
    )
    cli.ok(
        "bcp",
        "finding-add",
        "--code",
        "BF-1",
        "--exercise",
        "EX-1",
        "--severity",
        "major",
        "--description",
        "Call tree stale",
        "--due-on",
        "2027-03-01",
    )
    cli.ok("bcp", "findings", "--status", "open")
    cli.ok("bcp", "list")
    cli.ok("bcp", "show", "BCP-1")


def test_insurance_group_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "insurance",
        "policy-add",
        "--code",
        "POL-1",
        "--kind",
        "property",
        "--insurer",
        "Acme Mutual",
        "--cover-limit",
        "500000.00",
        "--premium",
        "12000.00",
        "--excess",
        "1000.00",
        "--starts-on",
        "2027-01-01",
        "--ends-on",
        "2027-12-31",
        "--renewal-due-on",
        "2027-11-01",
    )
    cli.ok("insurance", "policy-status", "POL-1", "--status", "active")
    assert cli("insurance", "cover-summary", "--as-of", "2027-06-01") == 1  # gaps
    cli.ok(
        "insurance",
        "claim-open",
        "--code",
        "CC-1",
        "--policy",
        "POL-1",
        "--kind",
        "property_damage",
        "--claimed",
        "40000.00",
        "--occurred-on",
        "2027-03-10",
    )
    cli.ok(
        "insurance",
        "claim-notify",
        "CC-1",
        "--reported-on",
        "2027-03-15",
        "--insurer-reference",
        "REF-1",
    )
    cli.ok("insurance", "claim-reserve", "CC-1", "--reserve", "35000.00")
    cli.ok("insurance", "claim-settle", "CC-1", "--paid", "38000.00", "--closed-on", "2027-06-01")
    assert (
        cli("insurance", "loss-ratio", "--period-start", "2027-01-01", "--period-end", "2027-12-31")
        == 1
    )  # 38000/12000 > 100%
    out = capsys.readouterr().out
    assert "loss_ratio_percent=316.67" in out
    cli.ok(
        "insurance",
        "frequency-severity",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-12-31",
    )
    cli.ok("insurance", "renewal-pipeline", "--as-of", "2027-10-01")
    assert cli("insurance", "renewal-pipeline", "--as-of", "2027-11-02") == 1
    cli.ok(
        "insurance",
        "policy-renew",
        "POL-1",
        "--new-code",
        "POL-2",
        "--premium",
        "13200.00",
        "--starts-on",
        "2028-01-01",
        "--ends-on",
        "2028-12-31",
    )
    cli.ok("insurance", "claims", "--status", "settled")
    cli.ok("insurance", "exposure")


def test_audit_mgmt_group_flow(cli: Cli) -> None:
    cli.ok(
        "audit-mgmt",
        "plan",
        "--code",
        "AUD-1",
        "--kind",
        "internal",
        "--title",
        "Chemical store",
        "--planned-start-on",
        "2027-02-01",
        "--planned-end-on",
        "2027-02-10",
    )
    cli.ok("audit-mgmt", "start", "AUD-1", "--actual-start-on", "2027-02-01")
    cli.ok(
        "audit-mgmt",
        "finding-add",
        "--code",
        "AF-1",
        "--audit",
        "AUD-1",
        "--severity",
        "major",
        "--title",
        "Bund too small",
        "--due-on",
        "2027-03-01",
    )
    assert cli("audit-mgmt", "findings-overdue", "--as-of", "2027-03-02") == 1
    cli.ok(
        "audit-mgmt",
        "finding-respond",
        "AF-1",
        "--response",
        "Ordered",
        "--response-on",
        "2027-02-15",
    )
    cli.ok("audit-mgmt", "finding-status", "AF-1", "--status", "in_progress")
    cli.ok("audit-mgmt", "finding-status", "AF-1", "--status", "ready_for_verification")
    # Responder was the default actor; verification needs a second person.
    assert cli("audit-mgmt", "finding-verify", "AF-1", "--verified-on", "2027-02-28") == 2
    cli.ok("audit-mgmt", "finding-verify", "AF-1", "--verified-on", "2027-02-28", actor="pat")
    cli.ok("audit-mgmt", "status", "AUD-1", "--status", "reporting")
    cli.ok(
        "audit-mgmt",
        "complete",
        "AUD-1",
        "--actual-end-on",
        "2027-02-10",
        "--report-reference",
        "REP-1",
        "--opinion",
        "needs_improvement",
    )
    cli.ok("audit-mgmt", "programme", "--period-start", "2027-01-01", "--period-end", "2027-12-31")
    cli.ok("audit-mgmt", "list")
    cli.ok("audit-mgmt", "findings-summary")


def test_compliance_cal_group_flow(cli: Cli) -> None:
    cli.ok(
        "compliance-cal",
        "obligation-add",
        "--code",
        "OBL-1",
        "--title",
        "Quarterly sampling",
        "--category",
        "environmental",
        "--frequency",
        "quarterly",
        "--first-due-on",
        "2027-03-31",
    )
    cli.ok("compliance-cal", "generate", "--through-on", "2027-12-31")
    assert cli("compliance-cal", "overdue", "--as-of", "2027-04-01") == 1
    assert (
        cli(
            "compliance-cal",
            "complete",
            "OBL-1-2027-03-31",
            "--completed-on",
            "2027-03-31",
            "--attestation",
            "Done",
        )
        == 2
    )
    cli.ok(
        "compliance-cal",
        "evidence-add",
        "--code",
        "EV-1",
        "--occurrence",
        "OBL-1-2027-03-31",
        "--filename",
        "report.pdf",
        "--sha256",
        HASH,
        "--size-bytes",
        "2048",
        "--captured-on",
        "2027-03-30",
    )
    cli.ok(
        "compliance-cal",
        "complete",
        "OBL-1-2027-03-31",
        "--completed-on",
        "2027-03-31",
        "--attestation",
        "Sampling filed",
    )
    cli.ok("compliance-cal", "evidence", "--occurrence", "OBL-1-2027-03-31")
    cli.ok("compliance-cal", "occurrences", "--status", "completed")
    cli.ok("compliance-cal", "waive", "OBL-1-2027-06-30", "--reason", "Plant closed")
    assert (
        cli(
            "compliance-cal",
            "summary",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-12-31",
        )
        == 1
    )  # two still pending
    cli.ok("compliance-cal", "obligations")


def test_json_output_and_bad_input(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    add_risk(cli)
    capsys.readouterr()
    status = cli("--json", "risk", "show", "R-1")
    assert status == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "R-1"
    assert payload["residual_score"] == 10
    assert cli("risk", "show", "NOPE") == 2
    assert cli("insurance", "policy-show", "NOPE") == 2
    assert cli("audit-mgmt", "show", "NOPE") == 2
    assert cli("compliance-cal", "occurrence-show", "NOPE") == 2
    assert cli("bcp", "show", "NOPE") == 2
