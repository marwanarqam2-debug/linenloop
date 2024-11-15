"""Maritime CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from linenloop.db import Database
from maritime_seed import seed_all_closed, seed_turnaround


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    seed_all_closed(db)
    db.close()


def test_port_vessel_route_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "maritime",
        "port-add",
        "--code",
        "SOU",
        "--name",
        "Southampton",
        "--country",
        "GB",
        "--berths",
        "2",
        "--laundry-capacity-pieces-per-day",
        "48000",
        "--turnaround-crews",
        "4",
    )
    cli.ok(
        "maritime",
        "port-add",
        "--code",
        "BCN",
        "--name",
        "Barcelona",
        "--country",
        "ES",
        "--berths",
        "3",
        "--laundry-capacity-pieces-per-day",
        "36000",
        "--turnaround-crews",
        "3",
    )
    assert cli("maritime", "port-list", "--code", "SOU") == 0
    assert "laundry_capacity_pieces_per_day=48000" in capsys.readouterr().out
    cli.ok(
        "maritime",
        "vessel-add",
        "--code",
        "AURORA",
        "--name",
        "Aurora",
        "--vessel-class",
        "cruise",
        "--operator",
        "Aurora Cruises",
        "--home-port",
        "SOU",
        "--berths",
        "1000",
        "--crew",
        "400",
        "--gross-tonnage",
        "100000",
    )
    cli.ok(
        "maritime",
        "route-add",
        "--code",
        "MED",
        "--name",
        "Med",
        "--origin-port",
        "SOU",
        "--destination-port",
        "BCN",
        "--distance-nm",
        "1200",
        "--typical-minutes",
        "2880",
        "--legs",
        "SOU:0,BCN:600",
    )
    assert cli("maritime", "vessel-list", "--kind", "route", "--code", "MED") == 0
    out = capsys.readouterr().out
    assert "leg_count=2" in out
    assert cli("maritime", "vessel-status", "AURORA", "--status", "laid_up") == 0
    capsys.readouterr()
    assert cli("maritime", "vessel-status", "AURORA", "--status", "active") == 0
    # Duplicate code and missing actor are unusable input, exit 2.
    assert (
        cli(
            "maritime",
            "port-add",
            "--code",
            "SOU",
            "--name",
            "Again",
            "--country",
            "GB",
            "--berths",
            "1",
            "--laundry-capacity-pieces-per-day",
            "100",
            "--turnaround-crews",
            "1",
        )
        == 2
    )
    assert cli("maritime", "port-status", "BCN", "--status", "closed", actor=None) == 2
    assert cli("maritime", "port-list", "--code", "NOPE") == 2


def test_turnaround_flow_and_infeasible_exit_1(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    db = Database(cli.path)
    db.migrate()
    seed_turnaround(db)
    db.close()
    assert cli("maritime", "turnaround-list", "--code", "TA-1") == 0
    out = capsys.readouterr().out
    assert "required_pieces=5900" in out
    assert "capacity_pieces=16000" in out
    cli.ok("maritime", "port-call-status", "CALL-1", "--status", "confirmed")
    cli.ok("maritime", "turnaround-advance", "TA-1", "--status", "ready")
    cli.ok("maritime", "turnaround-advance", "TA-1", "--status", "in_progress")
    cli.ok(
        "maritime",
        "turnaround-advance",
        "TA-1",
        "--status",
        "completed",
        "--delivered-pieces",
        "5900",
        "--collected-pieces",
        "5400",
        "--on",
        "2027-06-01",
    )
    assert cli("maritime", "turnaround-list", "--code", "TA-1") == 0
    assert "charge_cents=10915.00" in capsys.readouterr().out
    # An infeasible plan is stored and exits 1, naming the shortfall.
    cli.ok(
        "maritime",
        "port-call-add",
        "--code",
        "CALL-T",
        "--vessel",
        "AURORA",
        "--port",
        "TINY",
        "--purpose",
        "turnaround",
        "--arrives-at",
        "2027-06-02T06:00",
        "--departs-at",
        "2027-06-02T12:00",
        "--passengers-disembark",
        "100",
        "--passengers-embark",
        "100",
    )
    assert (
        cli(
            "maritime",
            "turnaround-plan",
            "--code",
            "TA-T",
            "--port-call",
            "CALL-T",
            "--programme",
            "CRUISE-SET",
            "--window-start",
            "2027-06-02T07:00",
            "--window-end",
            "2027-06-02T09:00",
            "--disembark-sets",
            "100",
            "--embark-sets",
            "100",
            "--crew-sets",
            "0",
        )
        == 1
    )
    assert "shortfall_pieces=400" in capsys.readouterr().out
    assert cli("maritime", "turnaround-list", "--code", "TA-T") == 1


def test_airline_rail_billing_report_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("maritime", "airline-list", "--kind", "flight", "--code", "FL-1") == 0
    out = capsys.readouterr().out
    assert "loss_count=20" in out
    assert "charge_cents=740.00" in out
    assert cli("maritime", "rail-list", "--kind", "cycle", "--code", "CY-1") == 0
    assert "lost_sets=2" in capsys.readouterr().out
    cli.ok(
        "maritime",
        "billing-run",
        "--code",
        "BILL-1",
        "--period-start",
        "2027-06-01",
        "--period-end",
        "2027-06-30",
        "--splits",
        "operator=70,port=30",
    )
    capsys.readouterr()
    assert cli("maritime", "billing-list", "--code", "BILL-1") == 0
    out = capsys.readouterr().out
    assert "total_cents=12459.00" in out
    assert "reconciled=True" in out
    cli.ok("maritime", "billing-run", "--code", "BILL-1", "--finalise-on", "2027-07-01")
    # Reports with losses/shortfalls exit 1; capacity exits 0 here.
    assert (
        cli(
            "maritime",
            "report",
            "--kind",
            "shortfalls",
            "--period-start",
            "2027-06-01",
            "--period-end",
            "2027-06-30",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        cli(
            "maritime",
            "report",
            "--kind",
            "capacity",
            "--period-start",
            "2027-06-01",
            "--period-end",
            "2027-06-01",
        )
        == 0
    )
    assert (
        cli(
            "maritime",
            "report",
            "--kind",
            "weather",
            "--period-start",
            "2027-06-01",
            "--period-end",
            "2027-06-30",
        )
        == 2
    )


def test_cli_money_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "maritime",
        "station-add",
        "--code",
        "LHR-S",
        "--name",
        "Heathrow",
        "--airport-code",
        "LHR",
        "--country",
        "GB",
        "--daily-capacity-pieces",
        "1000",
    )
    cli.ok(
        "maritime",
        "blanket-programme-add",
        "--code",
        "BA-BLANKET",
        "--airline",
        "BA",
        "--station",
        "LHR-S",
        "--blanket-kind",
        "blanket",
        "--par-count",
        "500",
        "--uplift-per-flight",
        "200",
        "--unit-price",
        "1.20",
        "--loss-charge",
        "25.00",
    )
    capsys.readouterr()
    # Fractional cents are refused, exit 2.
    assert (
        cli(
            "maritime",
            "blanket-programme-add",
            "--code",
            "VS-B",
            "--airline",
            "VS",
            "--station",
            "LHR-S",
            "--blanket-kind",
            "blanket",
            "--par-count",
            "100",
            "--uplift-per-flight",
            "50",
            "--unit-price",
            "1.234",
            "--loss-charge",
            "25.00",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli("--json", "maritime", "airline-list", "--kind", "programme", "--code", "BA-BLANKET")
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["unit_price_cents"] == 120
    assert payload["loss_charge_cents"] == 2500
    assert payload["station_code"] == "LHR-S"


def test_cli_ship_programme_and_voyage(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("maritime", "ship-programme-list", "--code", "CRUISE-SET", "--vessel", "AURORA") == 0
    out = capsys.readouterr().out
    assert "itemised_pieces_per_set=6" in out
    assert cli("maritime", "voyage-list", "--code", "VOY-1") == 0
    assert "port_call_count=1" in capsys.readouterr().out
    assert cli("maritime", "port-call-list", "--vessel", "AURORA") == 0
    assert "CALL-1" in capsys.readouterr().out
    # Retiring the programme over no live turnarounds succeeds.
    assert cli("maritime", "ship-programme-status", "CRUISE-SET", "--status", "retired") == 0
