"""Defence CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pytest

from conftest import Cli
from defence_seed import army, contaminated_issue, relief
from linenloop.db import Database


def seed_army(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    army(db)
    db.close()


def seed_relief(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    relief(db)
    db.close()


def test_deployment_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_army(cli)
    capsys.readouterr()
    assert cli("defence", "kit-quote", "FIELD-KIT", "--personnel", "100") == 0
    out = capsys.readouterr().out
    assert "total_pieces=330" in out
    assert "wash_cents=242.00" in out
    assert (
        cli(
            "defence",
            "deployment-add",
            "--code",
            "DEP-1",
            "--kit",
            "FIELD-KIT",
            "--personnel",
            "100",
            "--starts-on",
            "2027-03-01",
            "--ends-on",
            "2027-03-20",
            "--damage-bps",
            "2500",
        )
        == 0
    )
    capsys.readouterr()
    # Over-issue is unusable input, exit 2.
    assert (
        cli(
            "defence",
            "deployment-issue",
            "DEP-1",
            "--on",
            "2027-03-01",
            "--lines",
            "BLANKET=221",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "deployment-issue",
            "DEP-1",
            "--on",
            "2027-03-01",
            "--lines",
            "BLANKET=220,SHEET-D=110",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "deployment-return",
            "DEP-1",
            "--on",
            "2027-03-22",
            "--lines",
            "BLANKET=200:10:10,SHEET-D=105:5:0",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "charges_cents=226.70" in out
    assert (
        cli(
            "defence",
            "deployment-status",
            "DEP-1",
            "--status",
            "closed",
            "--on",
            "2027-03-22",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "contract-statement",
            "LAUN-1",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-31",
        )
        == 0
    )
    assert "total_cents=226.70" in capsys.readouterr().out


def test_allocation_shortage_is_negative_exit_1(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_relief(cli)
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "allocation-run",
            "--code",
            "ALLOC-1",
            "--stockpile",
            "REG-1",
            "--item",
            "BLANKET",
            "--on",
            "2027-05-03",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "total_allocated=100" in out
    assert "shortfall_pieces=100" in out
    # Overview is negative while the shortfall stands.
    assert cli("defence", "overview", "--as-of", "2027-05-03") == 1
    capsys.readouterr()
    # Dispatch by the run's creator is unusable; another actor works.
    assert cli("defence", "allocation-dispatch", "ALLOC-1", "--on", "2027-05-04") == 2
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "allocation-dispatch",
            "ALLOC-1",
            "--on",
            "2027-05-04",
            actor="rue",
        )
        == 0
    )
    assert "status=dispatched" in capsys.readouterr().out
    assert cli("defence", "relief-show", "FLOOD-1") == 0
    assert "delivered_pieces=83" in capsys.readouterr().out


def test_uniform_decon_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    contaminated_issue(db)
    db.close()
    capsys.readouterr()
    # Weaker than the programme protocol: exit 2.
    assert (
        cli(
            "defence",
            "decon-add",
            "--code",
            "DECON-1",
            "--issue",
            "ISS-1",
            "--contaminant",
            "smoke",
            "--protocol",
            "standard",
            "--pieces",
            "1",
            "--cost-per-piece",
            "9.00",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "decon-add",
            "--code",
            "DECON-1",
            "--issue",
            "ISS-1",
            "--contaminant",
            "smoke",
            "--protocol",
            "enhanced",
            "--pieces",
            "1",
            "--cost-per-piece",
            "9.00",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "decon-complete",
            "DECON-1",
            "--on",
            "2027-04-05",
            "--cleared",
            "1",
            actor="rue",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "status=cleared" in out
    assert "total_cost_cents=9.00" in out
    assert cli("defence", "issue-overdue", "--as-of", "2027-04-05") == 0
    capsys.readouterr()


def test_readiness_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_relief(cli)
    capsys.readouterr()
    # A unit with no contract zeroes coverage; stockpile is half full.
    assert (
        cli(
            "defence",
            "unit-add",
            "--code",
            "BN-9",
            "--customer",
            "MOD-01",
            "--name",
            "Uncovered Battalion",
            "--kind",
            "army",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "defence",
            "readiness-generate",
            "--code",
            "READY-1",
            "--as-of",
            "2027-05-03",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "overall_bps=6500" in out
    assert (
        cli(
            "defence",
            "readiness-publish",
            "READY-1",
            "--on",
            "2027-05-04",
            actor="rue",
        )
        == 0
    )
    assert "status=published" in capsys.readouterr().out
    assert cli("defence", "unit-show", "NOPE-1") == 2
    capsys.readouterr()
