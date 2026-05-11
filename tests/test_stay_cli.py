"""Stay CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from linenloop.db import Database
from stay_seed import SECOND, stay_world


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    stay_world(db)
    db.close()


def test_property_pack_booking_flow_text_and_json(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("stay", "property-show", "PARK-1")
    out = capsys.readouterr().out
    assert "open_seasons=1" in out and "total_sleeps=10" in out
    assert cli("--json", "stay", "pack-show", "PACK-1") == 0
    pack = json.loads(capsys.readouterr().out)
    assert pack["pieces_per_set"] == 6
    assert pack["par_charge_cents"] == 3600
    cli.ok(
        "stay",
        "booking-add",
        "--code",
        "BK-9",
        "--unit",
        "APT-1B",
        "--guest",
        "GUEST-9",
        "--party",
        "2",
        "--arrives",
        "2027-07-01",
        "--departs",
        "2027-07-03",
    )
    assert "nights=2" in capsys.readouterr().out
    cli.ok("stay", "booking-status", "BK-9", "--status", "checked_in", "--on", "2027-07-01")
    capsys.readouterr()
    cli.ok("stay", "booking-list", "--unit", "APT-1B", "--status", "checked_in")
    assert "BK-9" in capsys.readouterr().out
    # Unusable input is exit 2, not a traceback.
    assert (
        cli(
            "stay",
            "booking-add",
            "--code",
            "BK-Z",
            "--unit",
            "NOPE",
            "--guest",
            "GUEST-Z",
            "--party",
            "1",
            "--arrives",
            "2027-07-01",
            "--departs",
            "2027-07-02",
        )
        == 2
    )
    capsys.readouterr()


def test_money_entered_as_decimal_strings(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "stay",
        "pack-add",
        "--code",
        "PACK-9",
        "--name",
        "Studio pack",
        "--price",
        "12.50",
        "--unit-kind",
        "studio",
        "--par-sets",
        "2",
    )
    out = capsys.readouterr().out
    assert "price_cents=12.50" in out
    # Fractional cents are refused, never rounded silently.
    assert (
        cli(
            "stay",
            "pack-add",
            "--code",
            "PACK-Z",
            "--name",
            "Bad",
            "--price",
            "12.505",
        )
        == 2
    )
    capsys.readouterr()
    cli.ok(
        "stay",
        "term-add",
        "--code",
        "TERM-9",
        "--unit",
        "SHR-1",
        "--resident",
        "RES-9",
        "--starts",
        "2027-09-06",
        "--ends",
        "2027-09-19",
        "--weekly-charge",
        "9.00",
        "--deposit",
        "18.00",
    )
    assert "total_charge_cents=18.00" in capsys.readouterr().out


def test_changeover_shortfall_and_overview_exit_one(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    # CO-1 is due 2027-07-05; on 2027-07-06 it is overdue.
    assert cli("stay", "overview", "--as-of", "2027-07-06") == 1
    out = capsys.readouterr().out
    assert "changeovers_overdue=1" in out and "ready=False" in out
    assert (
        cli(
            "stay",
            "changeover-complete",
            "CO-1",
            "--actual-sets",
            "1",
            "--on",
            "2027-07-06",
        )
        == 1
    )
    assert "shortfall_sets=1" in capsys.readouterr().out
    assert cli("stay", "overview", "--as-of", "2027-07-06") == 0
    capsys.readouterr()
    cli.ok(
        "stay",
        "changeover-complete",
        "CO-2",
        "--actual-sets",
        "2",
        "--on",
        "2027-07-10",
    )
    assert "quoted_charge_cents=45.00" in capsys.readouterr().out


def test_claim_and_charge_run_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "stay",
        "changeover-complete",
        "CO-1",
        "--actual-sets",
        "2",
        "--on",
        "2027-07-05",
    )
    capsys.readouterr()
    cli.ok(
        "stay",
        "claim-add",
        "--code",
        "CLM-1",
        "--unit",
        "APT-1A",
        "--description",
        "Two bath towels missing",
        "--unit-charge",
        "9.00",
        "--quantity",
        "2",
        "--booking",
        "BK-1",
        "--item",
        "TWL-B",
    )
    assert "total_cents=18.00" in capsys.readouterr().out
    # The reporter cannot approve their own claim.
    assert cli("stay", "claim-move", "CLM-1", "--status", "approved", "--on", "2027-07-06") == 2
    capsys.readouterr()
    cli.ok(
        "stay",
        "claim-move",
        "CLM-1",
        "--status",
        "approved",
        "--on",
        "2027-07-06",
        actor=SECOND,
    )
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "stay",
            "charge-run-build",
            "--code",
            "RUN-1",
            "--property",
            "APT-1",
            "--period-start",
            "2027-07-01",
            "--period-end",
            "2027-07-31",
            "--shared-pool",
            "10.01",
        )
        == 0
    )
    run = json.loads(capsys.readouterr().out)
    assert run["total_cents"] == 6401
    assert run["subtotals_cents"]["shared_pool"] == 1001
    cli.ok(
        "stay",
        "charge-run-move",
        "RUN-1",
        "--status",
        "posted",
        "--on",
        "2027-08-01",
        actor=SECOND,
    )
    capsys.readouterr()
    cli.ok("stay", "charge-run-list", "--status", "posted")
    assert "RUN-1" in capsys.readouterr().out


def test_season_peak_and_occupancy_leaves(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok("stay", "season-list", "--property", "PARK-1", "--status", "open")
    assert "SUMMER-27" in capsys.readouterr().out
    cli.ok(
        "stay",
        "peak-add",
        "--code",
        "PEAK-1",
        "--property",
        "PARK-1",
        "--name",
        "August peak",
        "--starts",
        "2027-08-27",
        "--ends",
        "2027-08-30",
        "--occupancy-bps",
        "10000",
        "--sets-per-unit",
        "2",
        "--extra-bps",
        "2500",
    )
    assert "required_sets=5" in capsys.readouterr().out
    cli.ok(
        "stay",
        "peak-status",
        "PEAK-1",
        "--status",
        "approved",
        "--on",
        "2027-08-01",
        actor=SECOND,
    )
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "stay",
            "occupancy-report",
            "--property",
            "APT-1",
            "--period-start",
            "2027-07-01",
            "--period-end",
            "2027-07-31",
        )
        == 0
    )
    report = json.loads(capsys.readouterr().out)
    assert report["booked_unit_nights"] == 4
    assert report["guest_nights"] == 12
    assert report["available_unit_nights"] == 62
    assert report["occupancy_bps"] == 645
    cli.ok("stay", "unit-list", "--property", "HALL-1")
    assert "ENS-1" in capsys.readouterr().out
    cli.ok("stay", "term-show", "TERM-1")
    assert "weeks=14" in capsys.readouterr().out
