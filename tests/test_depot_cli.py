"""Depot CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pytest

from conftest import Cli
from depot_seed import SECOND, depot_world, inspected_cold, peak_plan
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    depot_world(db)
    db.close()


def test_depot_and_uniform_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "depot",
        "depot-add",
        "--code",
        "DPT-1",
        "--name",
        "Northgate",
        "--kind",
        "cold_store",
        "--locker-count",
        "120",
        "--shower-count",
        "12",
    )
    cli.ok("depot", "status", "DPT-1", "--kind", "depot", "--status", "active")
    cli.ok(
        "depot",
        "shift-add",
        "--code",
        "SH-NIGHT",
        "--depot",
        "DPT-1",
        "--name",
        "Nights",
        "--kind",
        "nights",
        "--starts-at",
        "22:00",
        "--ends-at",
        "06:00",
        "--weekdays",
        "mon,tue,wed,thu,fri",
        "--headcount",
        "25",
        "--sets-per-person",
        "3",
    )
    cli.ok(
        "depot",
        "uniform-add",
        "--code",
        "UNI-DRV",
        "--depot",
        "DPT-1",
        "--role",
        "driver",
        "--name",
        "Driver uniform",
        "--sets-per-person",
        "3",
        "--wash-cycle-days",
        "7",
    )
    cli.ok(
        "depot",
        "uniform-line-add",
        "--programme",
        "UNI-DRV",
        "--garment",
        "SHIRT",
        "--garment-name",
        "Driver shirt",
        "--qty-per-set",
        "2",
        "--weekly-unit-charge-cents",
        "150",
        "--replacement-unit-cents",
        "3000",
    )
    cli.ok("depot", "status", "UNI-DRV", "--kind", "uniform", "--status", "active")
    capsys.readouterr()
    cli.ok("depot", "depot-show", "DPT-1")
    out = capsys.readouterr().out
    assert "shift_headcount=25" in out
    assert "sets_needed=75" in out
    cli.ok(
        "depot",
        "issue-add",
        "--code",
        "ISS-1",
        "--programme",
        "UNI-DRV",
        "--worker",
        "DRV-01",
        "--worker-name",
        "Dana Driver",
        "--size",
        "L",
        "--sets-issued",
        "3",
        "--issued-on",
        "2027-01-04",
        "--due-back-on",
        "2027-07-04",
    )
    cli.ok(
        "depot",
        "issue-return",
        "ISS-1",
        "--returned-sets",
        "2",
        "--lost-sets",
        "1",
        "--on",
        "2027-06-20",
    )
    capsys.readouterr()
    # Same actor cannot waive their own issue's loss: exit 2.
    assert cli("depot", "issue-close", "ISS-1", "--on", "2027-06-21", "--waive-cents", "1000") == 2
    capsys.readouterr()
    cli.ok(
        "depot",
        "issue-close",
        "ISS-1",
        "--on",
        "2027-06-21",
        "--waive-cents",
        "1000",
        actor=SECOND,
    )
    cli.ok("depot", "issue-list", "--status", "closed")
    assert "ISS-1" in capsys.readouterr().out


def test_cold_rotation_inspection_exits(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Breach is a negative answer, not an error.
    assert (
        cli(
            "depot",
            "rotation-record",
            "--code",
            "ROT-1",
            "--programme",
            "COLD-1",
            "--worker",
            "WH-01",
            "--shift-on",
            "2027-01-05",
            "--cycles",
            "4",
            "--exposure-minutes",
            "265",
            "--rest-minutes",
            "40",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "result=breach" in out
    assert "excess_minutes=25" in out
    cli.ok(
        "depot",
        "rotation-record",
        "--code",
        "ROT-2",
        "--programme",
        "COLD-1",
        "--worker",
        "WH-02",
        "--shift-on",
        "2027-01-05",
        "--cycles",
        "4",
        "--exposure-minutes",
        "230",
        "--rest-minutes",
        "65",
    )
    # Programme creator cannot inspect their own ensemble: exit 2.
    assert (
        cli(
            "depot",
            "inspection-record",
            "--code",
            "INSP-1",
            "--programme",
            "COLD-1",
            "--inspected-on",
            "2027-01-10",
            "--sample-count",
            "40",
            "--failed-count",
            "1",
        )
        == 2
    )
    capsys.readouterr()
    cli.ok(
        "depot",
        "inspection-record",
        "--code",
        "INSP-1",
        "--programme",
        "COLD-1",
        "--inspected-on",
        "2027-01-10",
        "--sample-count",
        "40",
        "--failed-count",
        "1",
        actor=SECOND,
    )
    # 4 failures in 40 is 1000 bps against a 500 ceiling: exit 1.
    assert (
        cli(
            "depot",
            "inspection-record",
            "--code",
            "INSP-2",
            "--programme",
            "COLD-1",
            "--inspected-on",
            "2027-04-08",
            "--sample-count",
            "40",
            "--failed-count",
            "4",
            actor=SECOND,
        )
        == 1
    )
    assert "result=fail" in capsys.readouterr().out


def test_agency_welfare_peak_charge_and_overview(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    db = Database(cli.path)
    inspected_cold(db)
    peak_plan(db)
    db.close()
    capsys.readouterr()
    cli.ok("depot", "overview", "--as-of", "2027-02-01")
    assert "ready=True" in capsys.readouterr().out
    # Peak week 35 against 30 kits: negative answer.
    assert cli("depot", "peak-check", "PEAK-1") == 1
    out = capsys.readouterr().out
    assert "shortfall_kits=5" in out
    cli.ok("depot", "peak-confirm", "PEAK-1", "--on", "2027-10-15", actor=SECOND)
    cli.ok(
        "depot",
        "agency-issue",
        "--code",
        "AGI-1",
        "--kit",
        "KIT-1",
        "--worker",
        "AGW-01",
        "--worker-name",
        "Alex Agency",
        "--starts-on",
        "2027-11-01",
        "--ends-on",
        "2027-12-24",
    )
    cli.ok(
        "depot",
        "agency-return",
        "AGI-1",
        "--returned-garments",
        "3",
        "--on",
        "2027-12-24",
    )
    capsys.readouterr()
    cli.ok("depot", "agency-list", "--status", "returned")
    assert "balance_cents=2.25" in capsys.readouterr().out
    # Towel shortage is a negative answer.
    assert (
        cli(
            "depot",
            "towel-count",
            "--code",
            "CNT-1",
            "--service",
            "WEL-1",
            "--counted-on",
            "2027-12-20",
            "--clean-count",
            "150",
            "--soiled-count",
            "70",
            "--in-use-count",
            "60",
        )
        == 1
    )
    assert "missing_count=20" in capsys.readouterr().out
    cli.ok(
        "depot",
        "charge-add",
        "--code",
        "CHG-1",
        "--name",
        "November",
        "--period-start",
        "2027-11-01",
        "--period-end",
        "2027-11-30",
        "--total-cents",
        "100001",
    )
    cli.ok(
        "depot",
        "charge-line-add",
        "--run",
        "CHG-1",
        "--depot",
        "DPT-1",
        "--weight",
        "83",
    )
    cli.ok(
        "depot",
        "charge-line-add",
        "--run",
        "CHG-1",
        "--depot",
        "DPT-2",
        "--weight",
        "17",
    )
    capsys.readouterr()
    cli.ok("depot", "charge-finalise", "CHG-1", "--on", "2027-12-05", actor=SECOND)
    out = capsys.readouterr().out
    assert "amount_cents=830.01" in out
    assert "share_bps=8300" in out
    # Balance owing, towel shortage and peak shortfall: not ready.
    assert cli("depot", "overview", "--as-of", "2027-12-28") == 1
    assert "ready=False" in capsys.readouterr().out


def test_actor_required_and_bad_status_kind(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "depot",
            "depot-add",
            "--code",
            "DPT-9",
            "--name",
            "No actor",
            "--kind",
            "warehouse",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
    assert cli("depot", "status", "DPT-1", "--kind", "bogus", "--status", "active") == 2
    capsys.readouterr()
    assert cli("depot", "depot-show", "NOPE-1") == 2
