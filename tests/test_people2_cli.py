"""People II CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_people2 import people2_checks
from people2_seed import (
    SECOND,
    apprenticeship_world,
    overtime_round,
    pattern_world,
    wellbeing_world,
)


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    apprenticeship_world(db)
    wellbeing_world(db)
    pattern_world(db)
    overtime_round(db)
    db.close()


def test_apprenticeship_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("people2", "programme-list", "--status", "active")
    assert "PRG-1" in capsys.readouterr().out
    cli.ok("people2", "apprentice-progress", "APP-1")
    assert "weighted_score_bps=8600" in capsys.readouterr().out
    # APP-2 is not completion-eligible: negative answer.
    assert cli("people2", "apprentice-progress", "APP-2") == 1
    capsys.readouterr()
    assert cli("--json", "people2", "cohort-report", "COH-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["mean_passed_weight_bps"] == 5000
    # A failed assessment exits 1; a mentor assessing exits 2.
    assert (
        cli(
            "people2",
            "assessment-add",
            "--code",
            "ASM-9",
            "--apprentice",
            "APP-2",
            "--milestone",
            "MS-2",
            "--assessed-on",
            "2027-06-01",
            "--assessor",
            "EXT-1",
            "--score-bps",
            "3000",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        cli(
            "people2",
            "assessment-add",
            "--code",
            "ASM-10",
            "--apprentice",
            "APP-1",
            "--milestone",
            "MS-1",
            "--assessed-on",
            "2027-06-01",
            "--assessor",
            "SUP-1",
            "--score-bps",
            "9000",
        )
        == 2
    )
    capsys.readouterr()
    cli.ok("people2", "apprentice-status", "APP-1", "--status", "completed", "--on", "2027-12-15")


def test_wellbeing_and_absence_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("people2", "wellbeing-summary", "WB-1")
    assert "participants=2" in capsys.readouterr().out
    assert (
        cli(
            "--json",
            "people2",
            "absence-linkage",
            "--programme",
            "WB-1",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-06-30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["absence_rate_difference_bps"] == 500
    # No snapshots in 2028: insufficient data is the negative answer.
    assert (
        cli(
            "people2",
            "absence-linkage",
            "--programme",
            "WB-1",
            "--period-start",
            "2028-01-01",
            "--period-end",
            "2028-06-30",
        )
        == 1
    )
    capsys.readouterr()


def test_pattern_optimisation_overtime_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("people2", "pattern-evaluate", "PAT-1")
    assert "fatigue_points=360" in capsys.readouterr().out
    # A violating pattern is created but answers negatively.
    assert (
        cli(
            "people2",
            "pattern-add",
            "--code",
            "PAT-BAD",
            "--name",
            "Nights",
            "--slots",
            "N,N,N,N,N,N,N,R",
        )
        == 1
    )
    capsys.readouterr()
    assert cli("people2", "pattern-evaluate", "PAT-BAD") == 1
    capsys.readouterr()
    cli.ok(
        "people2",
        "optimisation-run",
        "--code",
        "OPT-1",
        "--name",
        "Cover",
        "--horizon-days",
        "8",
        "--team-size",
        "4",
        "--demand-early",
        "1",
        "--demand-late",
        "1",
        "--demand-night",
        "1",
    )
    assert "objective_score=385" in capsys.readouterr().out
    assert cli("people2", "optimisation-adopt", "OPT-1", "--on", "2027-02-01") == 2
    capsys.readouterr()
    cli.ok("people2", "optimisation-adopt", "OPT-1", "--on", "2027-02-01", actor=SECOND)
    cli.ok("people2", "overtime-allocate", "OT-1")
    assert "gini_bps=667" in capsys.readouterr().out
    assert (
        cli(
            "--json",
            "people2",
            "overtime-fairness",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_minutes"] == 600
    cli.ok("people2", "overview", "--as-of", "2027-04-15")


def test_health_and_export_shape(cli: Cli) -> None:
    seed(cli)
    db = Database(cli.path)
    db.migrate()
    checks = people2_checks(db, table_names(db))
    failures = [check for check in checks if check["status"] == "fail"]
    assert failures == []
    assert EXPORT_VERSION == 67
    people2_tables = [name for name in TABLES if name.startswith("people2_")]
    assert len(people2_tables) == 21
    db.close()
