"""Flow CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from flow_seed import SECOND, flow_world
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    flow_world(db)
    db.close()


def test_plan_flow_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "flow",
        "plan-generate",
        "--code",
        "PLAN-1",
        "--network",
        "NET-1",
        "--profile",
        "WK-10",
        "--name",
        "Balanced week 10",
    )
    out = capsys.readouterr().out
    assert "total_allocated_grams=98000000" in out
    assert "peak_utilisation_bps=8000" in out
    # The drafter cannot approve their own plan: unusable, exit 2.
    assert cli("flow", "plan-approve", "PLAN-1", "--on", "2027-02-25") == 2
    capsys.readouterr()
    cli.ok("flow", "plan-approve", "PLAN-1", "--on", "2027-02-25", actor=SECOND)
    cli.ok("flow", "plan-adopt", "PLAN-1", "--on", "2027-02-26", actor=SECOND)
    capsys.readouterr()
    assert cli("--json", "flow", "plan-show", "PLAN-1") == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["status"] == "adopted"
    assert plan["total_transport_cents"] == 18_900
    assert len(plan["allocations"]) == 9
    cli.ok("flow", "node-list", "--network", "NET-1")
    assert "SOUTH" in capsys.readouterr().out
    assert cli("flow", "plan-show", "NOPE") == 2
    capsys.readouterr()


def test_bottleneck_and_overview_exit_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # SOUTH is saturated: the negative answer is exit 1, with data.
    assert (
        cli(
            "flow",
            "bottleneck-analyse",
            "--code",
            "BN-1",
            "--network",
            "NET-1",
            "--profile",
            "WK-10",
            "--on",
            "2027-02-24",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "constraint_code=SOUTH" in out
    assert "constraint_utilisation_bps=10000" in out
    cli.ok("flow", "bottleneck-show", "BN-1")
    assert "rank_position=1" in capsys.readouterr().out
    # An open saturated constraint makes the overview not ready.
    assert cli("flow", "overview", "--as-of", "2027-02-27") == 1
    assert "ready=False" in capsys.readouterr().out


def test_toc_dbr_throughput_scenario_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "flow",
        "toc-add",
        "--code",
        "TOC-1",
        "--network",
        "NET-1",
        "--name",
        "Relieve SOUTH",
        "--constraint",
        "SOUTH",
        "--owner",
        "OPS",
        "--started-on",
        "2027-03-01",
    )
    cli.ok(
        "flow",
        "toc-step",
        "TOC-1",
        "--step",
        "identify",
        "--on",
        "2027-03-03",
        "--outcome",
        "SOUTH is the constraint",
    )
    out = capsys.readouterr().out
    assert "current_step=exploit" in out
    cli.ok(
        "flow",
        "dbr-add",
        "--code",
        "DBR-1",
        "--network",
        "NET-1",
        "--drum",
        "SOUTH",
        "--buffer-minutes",
        "120",
        "--rope-minutes",
        "60",
        "--release-interval-minutes",
        "60",
    )
    capsys.readouterr()
    assert cli("flow", "dbr-check", "DBR-1", "--queue-grams", "1500000") == 1
    assert "zone=red" in capsys.readouterr().out
    cli.ok("flow", "dbr-check", "DBR-1", "--queue-grams", "100000")
    assert "zone=green" in capsys.readouterr().out
    cli.ok(
        "flow",
        "throughput-add",
        "--code",
        "TP-W10",
        "--network",
        "NET-1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-07",
        "--revenue-cents",
        "1000000",
        "--truly-variable-cents",
        "300000",
        "--inventory-cents",
        "350000",
        "--operating-expense-cents",
        "500000",
        "--investment-cents",
        "2000000",
        "--constraint",
        "SOUTH",
    )
    assert "throughput_cents" in capsys.readouterr().out
    cli.ok(
        "flow",
        "scenario-add",
        "--code",
        "SC-OUT",
        "--network",
        "NET-1",
        "--profile",
        "WK-10",
        "--name",
        "SOUTH down",
        "--kind",
        "node_outage",
        "--target",
        "SOUTH",
    )
    capsys.readouterr()
    # Projected shortfall is the negative answer.
    assert cli("flow", "scenario-evaluate", "SC-OUT", "--on", "2027-02-24") == 1
    assert "projected_unallocated_grams=10500000" in capsys.readouterr().out
    assert (
        cli(
            "flow",
            "scenario-decide",
            "SC-OUT",
            "--decision",
            "adopt",
            "--on",
            "2027-02-25",
            "--plan-code",
            "PLAN-OUT",
            actor=SECOND,
        )
        == 2
    )
    capsys.readouterr()


def test_setup_leaves_from_scratch(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "flow",
        "network-add",
        "--code",
        "NET-9",
        "--name",
        "South region",
        "--owner",
        "OPS",
    )
    cli.ok(
        "flow",
        "node-add",
        "--code",
        "DEPOT",
        "--network",
        "NET-9",
        "--name",
        "Depot",
        "--kind",
        "dispatch",
        "--grams-per-hour",
        "100000",
        "--pieces-per-hour",
        "200",
    )
    cli.ok(
        "flow",
        "profile-add",
        "--code",
        "WK-1",
        "--network",
        "NET-9",
        "--name",
        "Week 1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-07",
    )
    cli.ok(
        "flow",
        "demand-add",
        "--profile",
        "WK-1",
        "--node",
        "DEPOT",
        "--grams",
        "1000000",
    )
    cli.ok("flow", "profile-status", "WK-1", "--status", "active")
    capsys.readouterr()
    cli.ok("flow", "demand-list", "WK-1")
    assert "total_demand_grams=1000000" in capsys.readouterr().out
    cli.ok("flow", "network-list", "--status", "active")
    assert "NET-9" in capsys.readouterr().out
    # Blank actor on a mutation is unusable input.
    assert (
        cli(
            "flow",
            "network-add",
            "--code",
            "NET-X",
            "--name",
            "X",
            "--owner",
            "OPS",
            actor="",
        )
        == 2
    )
    capsys.readouterr()
