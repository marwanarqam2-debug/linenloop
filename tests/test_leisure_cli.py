"""Leisure CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli, table_names
from leisure_seed import SECOND, full_world, leisure_world
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_leisure import leisure_checks


def seed(cli: Cli, full: bool = True) -> None:
    db = Database(cli.path)
    db.migrate()
    if full:
        full_world(db)
    else:
        leisure_world(db)
    db.close()


def test_venue_fixture_and_member_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, full=False)
    capsys.readouterr()
    cli.ok(
        "leisure",
        "fixture-add",
        "--code",
        "FIX-1",
        "--venue",
        "STAD-1",
        "--name",
        "Northgate v Rovers",
        "--starts-at",
        "2027-03-06T15:00",
        "--ends-at",
        "2027-03-06T17:00",
        "--expected-attendance",
        "16000",
        "--towels-per-attendee-bps",
        "2500",
    )
    assert "demand_towels=4000" in capsys.readouterr().out
    cli.ok("leisure", "fixture-complete", "FIX-1", "--actual-attendance", "15000")
    assert "demand_towels=3750" in capsys.readouterr().out
    assert cli("--json", "leisure", "site-list", "--chain", "FIT-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "GYM-1"
    assert payload[0]["active_members"] == 3
    assert payload[0]["monthly_fee_cents"] == 13000
    cli.ok("leisure", "member-status", "MEM-1", "--status", "frozen")
    assert "status=frozen" in capsys.readouterr().out
    # Duplicate code and unknown venue are unusable input: exit 2.
    assert (
        cli(
            "leisure",
            "venue-add",
            "--code",
            "STAD-1",
            "--name",
            "Again",
            "--kind",
            "stadium",
            "--capacity",
            "100",
        )
        == 2
    )
    capsys.readouterr()
    assert cli("leisure", "fixture-list", "--venue", "NOPE-1") == 0
    assert "STAD-1" not in capsys.readouterr().out


def test_towel_count_and_loss_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # 10 lost of 100 issued is 1000 bps, over the gym limit of 500.
    assert (
        cli(
            "leisure",
            "count-add",
            "--code",
            "CNT-9",
            "--programme",
            "TOW-GYM",
            "--counted-on",
            "2027-03-02",
            "--issued",
            "100",
            "--returned",
            "90",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "loss_bps=1000" in out
    assert "exceeds_limit=1" in out
    assert (
        cli(
            "leisure",
            "loss-report",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-31",
        )
        == 1
    )
    assert "TOW-GYM" in capsys.readouterr().out
    cli.ok(
        "leisure",
        "count-add",
        "--code",
        "CNT-10",
        "--programme",
        "TOW-GYM",
        "--counted-on",
        "2027-03-03",
        "--issued",
        "100",
        "--returned",
        "99",
    )
    capsys.readouterr()
    # Returned past issued is unusable: exit 2, error on stderr.
    assert (
        cli(
            "leisure",
            "count-add",
            "--code",
            "CNT-11",
            "--programme",
            "TOW-GYM",
            "--counted-on",
            "2027-03-04",
            "--issued",
            "100",
            "--returned",
            "101",
        )
        == 2
    )
    assert "exceeds issued" in capsys.readouterr().err


def test_turnaround_charge_pass_peak_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("leisure", "job-move", "JOB-1", "--status", "washing")
    cli.ok("leisure", "job-move", "JOB-1", "--status", "ready")
    capsys.readouterr()
    # Delivered 150 minutes late: negative answer, penalty priced.
    assert (
        cli(
            "leisure",
            "job-move",
            "JOB-1",
            "--status",
            "delivered",
            "--returned-at",
            "2027-03-07T20:30",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "late_minutes=150" in out
    assert "penalty_cents=75.00" in out
    cli.ok(
        "leisure",
        "charge-add",
        "--code",
        "CHG-1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-31",
        "--driver",
        "towel_issued",
        "--pool-cents",
        "14001",
    )
    capsys.readouterr()
    assert cli("--json", "leisure", "charge-show", "CHG-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["allocated_cents"] == 14001
    assert sum(line["allocated_cents"] for line in payload["lines"]) == 14001
    # The drafter cannot finalise; a second person can.
    assert cli("leisure", "charge-finalise", "CHG-1", "--on", "2027-04-01") == 2
    capsys.readouterr()
    cli.ok("leisure", "charge-finalise", "CHG-1", "--on", "2027-04-01", actor=SECOND)
    cli.ok(
        "leisure",
        "pass-redeem",
        "PASS-1",
        "--fixture",
        "FIX-1",
        "--admitted-on",
        "2027-03-06",
    )
    assert "used_count=1" in capsys.readouterr().out
    assert cli("leisure", "peak-approve", "PEAK-1", "--on", "2027-02-20") == 2
    capsys.readouterr()
    cli.ok("leisure", "peak-approve", "PEAK-1", "--on", "2027-02-20", actor=SECOND)
    assert "status=approved" in capsys.readouterr().out


def test_peak_short_and_overview_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Planned 1600 against required 1650: answered, but short.
    assert (
        cli(
            "leisure",
            "peak-add",
            "--code",
            "PEAK-S",
            "--venue",
            "STAD-1",
            "--name",
            "Short plan",
            "--period-start",
            "2027-04-01",
            "--period-end",
            "2027-04-30",
            "--baseline-daily-towels",
            "1000",
            "--planned-stock",
            "1600",
            "--peak-multiplier-bps",
            "15000",
            "--buffer-bps",
            "1000",
        )
        == 1
    )
    assert "shortfall=50" in capsys.readouterr().out
    # A recent loss breach means the overview is not ready.
    assert cli("leisure", "overview", "--as-of", "2027-03-06") == 1
    assert "ready=False" in capsys.readouterr().out
    assert cli("--json", "leisure", "overview", "--as-of", "2027-03-06") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is False
    assert payload["loss_breaches_last_30_days"] == 1
    # An unknown status value is unusable input.
    assert cli("leisure", "venue-status", "STAD-1", "--status", "bogus") == 2
    capsys.readouterr()


def test_spa_and_programme_creation(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli, full=False)
    capsys.readouterr()
    cli.ok(
        "leisure",
        "programme-add",
        "--code",
        "TOW-GYM",
        "--name",
        "Gym towels",
        "--par-level",
        "500",
        "--gym-site",
        "GYM-1",
        "--exchange-fee-cents",
        "50",
        "--loss-fee-cents",
        "800",
    )
    assert "owner_code=GYM-1" in capsys.readouterr().out
    cli.ok(
        "leisure",
        "point-add",
        "--programme",
        "TOW-GYM",
        "--name",
        "Reception",
        "--par-level",
        "300",
    )
    capsys.readouterr()
    cli.ok(
        "leisure",
        "treatment-add",
        "--code",
        "TRT-1",
        "--venue",
        "SPA-1",
        "--name",
        "Deep tissue",
        "--price-cents",
        "12000",
        "--linen-fee-cents",
        "900",
        "--towels-per-session",
        "2",
        "--robes-per-session",
        "1",
        "--sheets-per-session",
        "2",
    )
    capsys.readouterr()
    cli.ok(
        "leisure",
        "session-add",
        "--code",
        "SES-1",
        "--treatment",
        "TRT-1",
        "--session-on",
        "2027-03-02",
        "--session-count",
        "10",
    )
    assert "linen_charge_cents=90.00" in capsys.readouterr().out
    assert (
        cli(
            "--json",
            "leisure",
            "spa-report",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-31",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["pieces_used"] == 50


def test_export_version_and_health_wiring(cli: Cli) -> None:
    seed(cli)
    assert EXPORT_VERSION == 68
    assert "leisure_venues" in TABLES
    assert "leisure_peak_days" in TABLES
    db = Database(cli.path)
    db.migrate()
    failures = [check for check in leisure_checks(db, table_names(db)) if check["status"] == "fail"]
    db.close()
    assert failures == []
