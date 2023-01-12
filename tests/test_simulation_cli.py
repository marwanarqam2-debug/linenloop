"""Simulation CLI group end to end, including exit-1 negatives."""

from __future__ import annotations

import pytest

from conftest import Cli
from linenloop.cli.simulation import parse_params
from linenloop.errors import ValidationError


def test_parse_params_strict() -> None:
    assert parse_params(["days=5", "program=standard", "seed=-2"]) == {
        "days": 5,
        "program": "standard",
        "seed": -2,
    }
    assert parse_params([]) == {}
    assert parse_params(None) == {}
    with pytest.raises(ValidationError):
        parse_params(["days"])
    with pytest.raises(ValidationError):
        parse_params(["days="])
    with pytest.raises(ValidationError):
        parse_params(["days=5", "days=6"])


def _seed_cli(cli: Cli) -> None:
    cli.ok(
        "plant",
        "add",
        "--code",
        "NORTH",
        "--name",
        "North plant",
        "--daily-capacity-grams",
        "2000000",
    )
    cli.add_machine(code="W-1", plant="NORTH", name="Washer 1")
    cli.add_machine(code="W-2", plant="NORTH", name="Washer 2")
    cli.add_customer()
    cli.add_item(name="Queen sheet", weight_grams=500)
    cli.add_contract()
    cli.ok("contract", "line", "C-1", "--item", "SHT-Q", "--par", "100")
    cli.ok("contract", "activate", "C-1")


def test_simulation_cli_scenarios_and_runs(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    _seed_cli(cli)
    cli.ok(
        "sim",
        "scenario-add",
        "--code",
        "SC-1",
        "--name",
        "Base plant",
        "--kind",
        "plant",
        "--plant",
        "NORTH",
        "--seed",
        "7",
        "--param",
        "days=5",
        "--param",
        "jobs_per_day=10",
        "--param",
        "load_grams=60000",
    )
    cli.ok("sim", "scenario-list", "--kind", "plant")
    assert "SC-1" in capsys.readouterr().out
    cli.ok("sim", "scenario-show", "SC-1")
    cli.ok(
        "sim",
        "scenario-clone",
        "SC-1",
        "--new-code",
        "SC-2",
        "--param",
        "jobs_per_day=30",
    )
    cli.ok("sim", "scenario-run", "SC-1", "--run-code", "RUN-1")
    cli.ok("sim", "scenario-run", "SC-2", "--run-code", "RUN-2")
    cli.ok("sim", "run-list", "--scenario", "SC-1")
    cli.ok("sim", "compare", "--run-a", "RUN-1", "--run-b", "RUN-2")
    out = capsys.readouterr().out
    assert "jobs_offered" in out
    cli.ok("sim", "bottlenecks")
    cli.ok("sim", "scenario-archive", "SC-2")
    # Archived scenarios refuse to run: unusable input, exit 2.
    assert cli("sim", "scenario-run", "SC-2", "--run-code", "RUN-3") == 2
    # Unknown parameters are refused, not ignored.
    assert (
        cli(
            "sim",
            "scenario-add",
            "--code",
            "SC-3",
            "--name",
            "Typo",
            "--kind",
            "plant",
            "--plant",
            "NORTH",
            "--param",
            "load_gram=5",
        )
        == 2
    )


def test_simulation_cli_adhoc_engines(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    _seed_cli(cli)
    cli.ok(
        "sim",
        "plant-run",
        "--plant",
        "NORTH",
        "--days",
        "5",
        "--jobs-per-day",
        "10",
        "--load-grams",
        "60000",
        "--seed",
        "3",
    )
    assert "jobs_completed=50" in capsys.readouterr().out
    # An impossible load is a negative answer: everything queues/late.
    assert (
        cli(
            "sim",
            "plant-run",
            "--plant",
            "NORTH",
            "--days",
            "1",
            "--jobs-per-day",
            "200",
            "--load-grams",
            "120000",
            "--turnaround-minutes",
            "60",
        )
        == 1
    )
    cli.ok(
        "sim",
        "capacity",
        "--plant",
        "NORTH",
        "--demand-grams-per-day",
        "3000000",
        "--machine-monthly-cost-cents",
        "130000",
        "--outsource-cents-per-kg",
        "10",
    )
    # Demand no variant can meet exits 1.
    assert (
        cli(
            "sim",
            "capacity",
            "--plant",
            "NORTH",
            "--demand-grams-per-day",
            "50000000",
        )
        == 1
    )
    cli.ok(
        "sim",
        "contract",
        "--contract",
        "C-1",
        "--wash-cents-per-kg",
        "100",
        "--transport-cents-per-drop",
        "1000",
    )
    assert "npv_cents" in capsys.readouterr().out
    # A huge upfront investment makes NPV negative: exit 1.
    assert cli("sim", "contract", "--contract", "C-1", "--upfront-cents", "999999999") == 1
    capsys.readouterr()
    cli.ok(
        "sim",
        "montecarlo-loss",
        "--pieces",
        "1000",
        "--monthly-loss-bps",
        "100",
        "--replacement-cents",
        "2000",
        "--trials",
        "200",
        "--seed",
        "3",
    )
    assert "analytic_mean_cents=" in capsys.readouterr().out
    cli.ok(
        "sim",
        "montecarlo-demand",
        "--mean-per-day",
        "1000",
        "--stdev-per-day",
        "200",
        "--trials",
        "200",
        "--seed",
        "3",
    )
    cli.ok(
        "sim",
        "headroom",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
    cli.ok(
        "sim",
        "overview",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )


def test_simulation_cli_failed_run_exits_1(cli: Cli, capsys) -> None:  # type: ignore[no-untyped-def]
    _seed_cli(cli)
    cli.ok(
        "sim",
        "scenario-add",
        "--code",
        "SC-BAD",
        "--name",
        "Missing",
        "--kind",
        "profitability",
        "--param",
        "contract_code=C-404",
    )
    assert cli("sim", "scenario-run", "SC-BAD", "--run-code", "RUN-BAD") == 1
    assert "failed" in capsys.readouterr().out
    cli.ok("sim", "run-list", "--status", "failed")
