"""Electric-fleet CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from efleet_seed import efleet_world
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    efleet_world(db)
    db.close()


def test_registry_and_session_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("efleet", "ev-list", "--status", "active")
    cli.ok("efleet", "ev-show", "EV-1")
    cli.ok("efleet", "charger-list", "--plant", "NORTH")
    capsys.readouterr()
    # Connector mismatch is the negative answer, not an error.
    assert cli("efleet", "compatibility", "--ev", "EV-1", "--charger", "CH-2") == 1
    out = capsys.readouterr().out
    assert "compatible=False" in out
    cli.ok(
        "efleet",
        "session-record",
        "--code",
        "SES-1",
        "--ev",
        "EV-1",
        "--charger",
        "CH-1",
        "--started-at",
        "2027-06-01T23:00",
        "--ended-at",
        "2027-06-02T00:00",
        "--meter-start-wh",
        "100000",
        "--meter-end-wh",
        "127000",
        "--start-soc-bps",
        "2000",
        "--end-soc-bps",
        "7000",
    )
    out = capsys.readouterr().out
    assert "energy_wh=27000" in out
    assert "cost_cents=3.24" in out
    cli.ok("efleet", "session-show", "SES-1")
    cli.ok("efleet", "session-list", "--ev", "EV-1")
    cli.ok(
        "efleet",
        "charging-report",
        "--period-start",
        "2027-06-01",
        "--period-end",
        "2027-06-30",
    )
    # Unknown ev is unusable input (exit 2).
    assert cli("efleet", "ev-show", "EV-99") == 2
    capsys.readouterr()


def test_plan_battery_carbon_wellbeing_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "efleet",
        "plan-add",
        "--code",
        "PL-1",
        "--ev",
        "EV-1",
        "--charger",
        "CH-1",
        "--planned-start",
        "2027-06-02T04:00",
        "--departure-at",
        "2027-06-02T06:00",
        "--current-soc-bps",
        "2000",
        "--target-soc-bps",
        "8000",
        "--route",
        "RT-1",
    )
    cli.ok("efleet", "plan-confirm", "PL-1")
    cli.ok("efleet", "plan-board", "--on", "2027-06-02")
    capsys.readouterr()
    # Infeasible plan: answered, but negative (exit 1).
    assert (
        cli(
            "efleet",
            "plan-add",
            "--code",
            "PL-2",
            "--ev",
            "EV-1",
            "--charger",
            "CH-1",
            "--planned-start",
            "2027-06-03T05:50",
            "--departure-at",
            "2027-06-03T06:00",
            "--current-soc-bps",
            "2000",
            "--target-soc-bps",
            "8000",
        )
        == 1
    )
    assert cli("efleet", "plan-confirm", "PL-2") == 2
    cli.ok("efleet", "plan-cancel", "PL-2")
    cli.ok("efleet", "plan-complete", "PL-1")
    cli.ok(
        "efleet",
        "battery-record",
        "--code",
        "BC-1",
        "--ev",
        "EV-1",
        "--checked-on",
        "2027-06-01",
        "--odometer-m",
        "10000000",
        "--capacity-wh",
        "57000",
        "--cycles",
        "80",
    )
    cli.ok("efleet", "battery-report", "--ev", "EV-1")
    cli.ok("efleet", "battery-fleet")
    cli.ok(
        "efleet",
        "route-plan-add",
        "--code",
        "RP-BASE",
        "--group",
        "GRP-1",
        "--ev",
        "EV-1",
        "--tariff",
        "DAY",
        "--distance-m",
        "120000",
        "--route",
        "RT-1",
        "--baseline",
    )
    cli.ok(
        "efleet",
        "route-plan-add",
        "--code",
        "RP-ALT",
        "--group",
        "GRP-1",
        "--ev",
        "EV-1",
        "--tariff",
        "NIGHT",
        "--distance-m",
        "100000",
    )
    cli.ok("efleet", "route-compare", "--group", "GRP-1")
    cli.ok("efleet", "route-plan-select", "RP-ALT")
    cli.ok("efleet", "carbon-report")
    cli.ok(
        "efleet",
        "assignment-record",
        "--code",
        "AS-1",
        "--driver",
        "DRV-1",
        "--shift-start",
        "2027-06-02T06:00",
        "--shift-end",
        "2027-06-02T14:00",
        "--route",
        "RT-1",
        "--ev",
        "EV-1",
        "--break-minutes",
        "45",
        "--driving-minutes",
        "300",
    )
    cli.ok(
        "efleet",
        "wellbeing-report",
        "--driver",
        "DRV-1",
        "--period-start",
        "2027-06-01",
        "--period-end",
        "2027-06-30",
    )
    cli.ok(
        "efleet",
        "wellbeing-fleet",
        "--period-start",
        "2027-06-01",
        "--period-end",
        "2027-06-30",
    )
    cli.ok("efleet", "overview", "--as-of", "2027-06-02")
    capsys.readouterr()


def test_efleet_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "efleet",
            "charge-quote",
            "--ev",
            "EV-1",
            "--charger",
            "CH-1",
            "--energy-wh",
            "27000",
            "--at",
            "2027-06-01T23:30",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["cost_cents"] == 324
    assert payload["tariff_code"] == "NIGHT"
    assert payload["compatible"] is True
