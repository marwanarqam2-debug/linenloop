"""Pharma CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from linenloop.db import Database
from pharma_seed import pharma_world, qualified_operator, releasable_batch


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    pharma_world(db)
    db.close()


def test_grade_programme_and_gowning_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "pharma",
        "grade-add",
        "--code",
        "GR-C",
        "--name",
        "Grade C",
        "--system",
        "eu_gmp",
        "--class-label",
        "C",
        "--particle-05-limit",
        "3520000",
        "--particle-5-limit",
        "29300",
        "--microbial-limit-cfu",
        "100",
    )
    cli.ok("pharma", "grade-status", "GR-C", "--status", "active")
    cli.ok("pharma", "grade-list", "--status", "active")
    cli.ok("pharma", "grade-show", "GR-B")
    cli.ok("pharma", "programme-list", "--status", "active")
    cli.ok("pharma", "programme-show", "PRG-B")
    # Unqualified operator: answered, but negative (exit 1).
    capsys.readouterr()
    assert (
        cli(
            "pharma",
            "gowning-check",
            "--operator",
            "OP-01",
            "--programme",
            "PRG-B",
            "--on",
            "2027-02-01",
        )
        == 1
    )
    assert "qualified=False" in capsys.readouterr().out
    cli.ok(
        "pharma",
        "gowning-add",
        "--code",
        "QUAL-1",
        "--operator",
        "OP-01",
        "--programme",
        "PRG-B",
    )
    for day in ("2027-01-05", "2027-01-06", "2027-01-07"):
        cli.ok(
            "pharma",
            "gowning-attempt",
            "QUAL-1",
            "--on",
            day,
            "--result",
            "pass",
            "--assessor",
            "ASR-01",
        )
    cli.ok(
        "pharma",
        "gowning-check",
        "--operator",
        "OP-01",
        "--programme",
        "PRG-B",
        "--on",
        "2027-02-01",
    )


def test_batch_release_flow_and_sod_exit(cli: Cli) -> None:
    seed(cli)
    cli.ok(
        "pharma",
        "batch-plan",
        "--code",
        "BAT-1",
        "--programme",
        "PRG-B",
        "--method",
        "gamma",
        "--quantity-sets",
        "100",
        "--min-dose-deci-kgy",
        "250",
        "--max-dose-deci-kgy",
        "400",
        "--planned-on",
        "2027-02-01",
    )
    cli.ok("pharma", "batch-process", "BAT-1", "--on", "2027-02-02", actor="processor")
    for index, dose in enumerate((260, 300, 340), start=1):
        cli.ok(
            "pharma",
            "dose-record",
            "--batch",
            "BAT-1",
            "--dosimeter",
            f"DOS-{index}",
            "--position",
            f"position-{index}",
            "--dose-deci-kgy",
            str(dose),
            actor="processor",
        )
    cli.ok(
        "pharma",
        "test-record",
        "--code",
        "T-BIO",
        "--batch",
        "BAT-1",
        "--kind",
        "bioburden",
        "--sample",
        "SMP-01",
        "--result-value",
        "40",
        "--limit-value",
        "100",
        "--tested-on",
        "2027-02-03",
        "--lab",
        "LAB-01",
    )
    cli.ok(
        "pharma",
        "test-record",
        "--code",
        "T-END",
        "--batch",
        "BAT-1",
        "--kind",
        "endotoxin",
        "--sample",
        "SMP-02",
        "--result-value",
        "120",
        "--limit-value",
        "250",
        "--tested-on",
        "2027-02-03",
        "--lab",
        "LAB-01",
    )
    cli.ok("pharma", "test-list", "--batch", "BAT-1")
    cli.ok("pharma", "batch-submit", "BAT-1", "--on", "2027-02-04", actor="submitter")
    # The processor may not release their own batch (exit 2).
    assert cli("pharma", "batch-release", "BAT-1", "--on", "2027-02-05", actor="processor") == 2
    cli.ok("pharma", "batch-release", "BAT-1", "--on", "2027-02-05", actor="releaser")
    cli.ok("pharma", "batch-show", "BAT-1")
    cli.ok("pharma", "batch-list", "--status", "released")
    cli.ok("pharma", "batch-audit", "BAT-1")
    cli.ok(
        "pharma",
        "billing-report",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    cli.ok("pharma", "overview", "--as-of", "2027-02-10")


def test_overview_blockers_exit_one(cli: Cli) -> None:
    seed(cli)
    db = Database(cli.path)
    releasable_batch(db)
    db.close()
    # Quarantine alone is not a blocker; an open investigation is.
    cli.ok("pharma", "overview", "--as-of", "2027-02-10")
    cli.ok(
        "pharma",
        "deviation-open",
        "--code",
        "DEV-1",
        "--source",
        "batch",
        "--severity",
        "critical",
        "--description",
        "Load pattern changed",
        "--on",
        "2027-02-10",
        "--batch",
        "BAT-1",
    )
    assert cli("pharma", "overview", "--as-of", "2027-02-10") == 1
    cli.ok(
        "pharma",
        "capa-add",
        "--code",
        "CAPA-1",
        "--title",
        "Re-map load",
        "--owner",
        "OWN-01",
        "--due",
        "2027-03-01",
    )
    cli.ok(
        "pharma",
        "deviation-close",
        "DEV-1",
        "--on",
        "2027-02-11",
        "--capa",
        "CAPA-1",
        actor="qa-lead",
    )
    cli.ok("pharma", "capa-status", "CAPA-1", "--status", "completed", "--on", "2027-02-20")
    assert (
        cli(
            "pharma",
            "capa-status",
            "CAPA-1",
            "--status",
            "verified",
            "--on",
            "2027-02-21",
        )
        == 2
    )  # completer cannot verify (default actor sam completed it)
    cli.ok(
        "pharma",
        "capa-status",
        "CAPA-1",
        "--status",
        "verified",
        "--on",
        "2027-02-21",
        actor="qa-lead",
    )


def test_protocol_and_oos_cli_flow(cli: Cli) -> None:
    seed(cli)
    cli.ok(
        "pharma",
        "protocol-add",
        "--code",
        "PQ-1",
        "--name",
        "Steriliser PQ",
        "--kind",
        "pq",
        "--plant",
        "NORTH",
        "--equipment",
        "IRR-01",
        "--programme",
        "PRG-B",
    )
    cli.ok(
        "pharma",
        "protocol-step-add",
        "--protocol",
        "PQ-1",
        "--sequence",
        "1",
        "--description",
        "Dose mapping",
        "--expected",
        "250..400 deci-kGy",
    )
    # Author cannot approve their own protocol.
    assert (
        cli(
            "pharma",
            "protocol-status",
            "PQ-1",
            "--status",
            "approved",
            "--on",
            "2027-01-10",
        )
        == 2
    )
    cli.ok(
        "pharma",
        "protocol-status",
        "PQ-1",
        "--status",
        "approved",
        "--on",
        "2027-01-10",
        actor="qa-lead",
    )
    cli.ok("pharma", "protocol-status", "PQ-1", "--status", "executing")
    cli.ok(
        "pharma",
        "protocol-step-execute",
        "--protocol",
        "PQ-1",
        "--sequence",
        "1",
        "--result",
        "pass",
        "--actual",
        "260..340",
        "--on",
        "2027-01-11",
    )
    cli.ok(
        "pharma",
        "protocol-status",
        "PQ-1",
        "--status",
        "completed",
        "--on",
        "2027-01-12",
    )
    # Bad input is exit 2, not a traceback.
    assert cli("pharma", "grade-show", "NOPE") == 2
    assert (
        cli(
            "pharma",
            "batch-plan",
            "--code",
            "BAT-X",
            "--programme",
            "PRG-B",
            "--method",
            "steam",
            "--quantity-sets",
            "10",
            "--min-dose-deci-kgy",
            "250",
            "--max-dose-deci-kgy",
            "400",
            "--planned-on",
            "2027-02-01",
        )
        == 2
    )


def test_pharma_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    qualified_operator(db)
    releasable_batch(db)
    db.close()
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "pharma",
            "batch-show",
            "BAT-1",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "quarantine"
    assert payload["total_cents"] == 450000
    assert payload["dose_mean_deci_kgy"] == 300
    assert (
        cli(
            "--json",
            "pharma",
            "gowning-check",
            "--operator",
            "OP-01",
            "--programme",
            "PRG-B",
            "--on",
            "2027-02-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["qualified"] is True
