"""Campus CLI: text, JSON and the 0/1/2 exit contract."""

from __future__ import annotations

import json

import pytest

from campus_seed import SECOND, campus_world, settled_world
from conftest import Cli
from linenloop.db import Database


def seed(cli: Cli, settled: bool = False) -> None:
    db = Database(cli.path)
    db.migrate()
    (settled_world if settled else campus_world)(db)
    db.close()


def test_estate_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("campus", "hall-show", "HALL-A")
    out = capsys.readouterr().out
    assert "par_sets=198" in out and "occupancy_bps=9000" in out
    assert cli("--json", "campus", "inst-show", "UNI-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["occupied_beds"] == 230
    assert payload["terms"][0]["code"] == "TERM-AUT"
    cli.ok("campus", "team-show", "TEAM-RUG")
    assert "kit_sets=28" in capsys.readouterr().out
    assert cli("campus", "hall-show", "NOPE") == 2


def test_full_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "campus",
        "inst-add",
        "--code",
        "UNI-9",
        "--name",
        "Hillcrest",
        "--kind",
        "university",
        "--crew-beds-per-day",
        "120",
    )
    cli.ok(
        "campus",
        "term-add",
        "--code",
        "T-9",
        "--institution",
        "UNI-9",
        "--label",
        "Autumn",
        "--starts-on",
        "2027-09-20",
        "--ends-on",
        "2027-12-10",
        "--arrival-on",
        "2027-09-13",
        "--departure-on",
        "2027-12-17",
    )
    cli.ok(
        "campus",
        "hall-add",
        "--code",
        "H-9",
        "--institution",
        "UNI-9",
        "--name",
        "Hill Hall",
        "--bed-capacity",
        "100",
        "--occupied-beds",
        "80",
        "--spare-bps",
        "2500",
        "--changes-per-week",
        "2",
    )
    cli.ok("campus", "hall-show", "H-9")
    assert "par_sets=100" in capsys.readouterr().out  # 80 plus 25% spare
    cli.ok(
        "campus",
        "wave-add",
        "--code",
        "W-9",
        "--term",
        "T-9",
        "--hall",
        "H-9",
        "--kind",
        "arrival",
        "--starts-on",
        "2027-09-13",
        "--ends-on",
        "2027-09-16",
        "--beds",
        "80",
    )
    # The planner cannot confirm their own wave; jo can.
    assert cli("campus", "wave-move", "W-9", "--status", "confirmed", "--on", "2027-09-10") == 2
    cli.ok(
        "campus", "wave-move", "W-9", "--status", "confirmed", "--on", "2027-09-10", actor=SECOND
    )
    cli.ok("campus", "hall-occupancy", "H-9", "--occupied-beds", "90")
    cli.ok("campus", "hall-show", "H-9")
    assert "par_sets=113" in capsys.readouterr().out  # ceil(90 * 1.25)


def test_kit_and_credit_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "campus",
        "fixture-add",
        "--code",
        "FIX-9",
        "--team",
        "TEAM-RUG",
        "--opponent",
        "OPP-WEST",
        "--fixture-on",
        "2027-10-09",
        "--kits-needed",
        "22",
    )
    cli.ok("campus", "fixture-issue", "FIX-9", "--on", "2027-10-08")
    # A return that raises a charge is the negative answer: exit 1.
    assert (
        cli(
            "campus",
            "fixture-return",
            "FIX-9",
            "--returned",
            "21",
            "--lost",
            "1",
            "--damaged",
            "0",
            "--on",
            "2027-10-10",
        )
        == 1
    )
    assert "charge_cents=45.00" in capsys.readouterr().out
    cli.ok("campus", "fixture-settle", "FIX-9", "--outcome", "paid", "--on", "2027-10-11")
    cli.ok(
        "campus",
        "credit-topup",
        "ACC-1",
        "--amount",
        "10.00",
        "--on",
        "2027-10-11",
        "--reference",
        "CARD-2",
    )
    cli.ok("campus", "credit-show", "ACC-1")
    assert "balance_cents=47.50" in capsys.readouterr().out
    # Spending past the balance is unusable input: exit 2.
    assert cli("campus", "credit-spend", "ACC-1", "--amount", "99.00", "--on", "2027-10-11") == 2


def test_charges_peak_and_overview_exits(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("--json", "campus", "charge-show", "CHG-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["reconciles"] is True
    assert payload["lines"][0]["amount_cents"] == 18000
    # The preparer cannot approve; jo can, then posting succeeds.
    assert cli("campus", "charge-approve", "CHG-1", "--on", "2027-12-11") == 2
    cli.ok("campus", "charge-approve", "CHG-1", "--on", "2027-12-11", actor=SECOND)
    cli.ok("campus", "charge-post", "CHG-1", "--on", "2027-12-12")
    assert (
        cli(
            "campus",
            "peak-plan",
            "--institution",
            "UNI-1",
            "--starts-on",
            "2027-09-13",
            "--ends-on",
            "2027-09-19",
        )
        == 0
    )
    assert "peak_daily_load_beds=45" in capsys.readouterr().out
    # Unpaid kit charge and overdue lost property: not ready, exit 1.
    assert cli("campus", "overview", "--as-of", "2027-10-20") == 1
    assert "ready=False" in capsys.readouterr().out


def test_overview_ready_exit_zero(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, settled=True)
    cli.ok("campus", "overview", "--as-of", "2027-12-12")
    assert "ready=True" in capsys.readouterr().out
    cli.ok("campus", "report-occupancy", "--institution", "UNI-1")
    out = capsys.readouterr().out
    assert "HALL-A" in out and "par_sets=198" in out


def test_fitting_and_lost_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "campus",
        "fitting-add",
        "--code",
        "FIT-9",
        "--institution",
        "UNI-1",
        "--cohort",
        "INTAKE-2027",
        "--session-on",
        "2027-09-15",
        "--capacity",
        "30",
    )
    cli.ok("campus", "fitting-book", "FIT-9", "--seats", "30", "--on", "2027-09-01")
    assert cli("campus", "fitting-book", "FIT-9", "--seats", "1", "--on", "2027-09-01") == 2
    cli.ok(
        "campus",
        "fitting-move",
        "FIT-9",
        "--status",
        "completed",
        "--on",
        "2027-09-15",
        "--attended",
        "27",
    )
    cli.ok("campus", "lost-list", "--institution", "UNI-1", "--status", "held")
    assert "LOST-1" in capsys.readouterr().out
    # Claiming after the deadline fails; disposal by jo succeeds.
    assert cli("campus", "lost-claim", "LOST-1", "--claimant", "STU-7", "--on", "2027-10-16") == 2
    cli.ok(
        "campus",
        "lost-dispose",
        "LOST-1",
        "--outcome",
        "donated",
        "--on",
        "2027-10-16",
        actor=SECOND,
    )
