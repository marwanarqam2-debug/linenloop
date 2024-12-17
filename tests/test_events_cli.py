"""Events CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from events_seed import collected_booking, seeded, towel_profile
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    seeded(db)
    towel_profile(db)
    db.close()


def seed_collected(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    collected_booking(db)
    db.close()


def test_venue_package_booking_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("events", "venue-show", "FEST") == 0
    assert "capacity=5000" in capsys.readouterr().out
    assert cli("events", "venue-list", "--kind", "gym") == 0
    out = capsys.readouterr().out
    assert "GYM1" in out and "FEST" not in out
    assert cli("events", "package-quote", "FEST-PACK", "--attendance", "250") == 0
    out = capsys.readouterr().out
    assert "rental_total_cents=160.00" in out
    assert "deposit_required_cents=495.00" in out
    assert (
        cli(
            "events",
            "booking-add",
            "--code",
            "EV-1",
            "--venue",
            "FEST",
            "--customer",
            "FEST-01",
            "--package",
            "FEST-PACK",
            "--title",
            "Riverside Live",
            "--starts-at",
            "2027-07-10T12:00",
            "--ends-at",
            "2027-07-10T23:00",
            "--attendance",
            "250",
        )
        == 0
    )
    capsys.readouterr()
    # Confirming without the deposit held is unusable, exit 2.
    assert cli("events", "booking-status", "EV-1", "--status", "confirmed") == 2
    capsys.readouterr()
    assert (
        cli(
            "events",
            "deposit-hold",
            "EV-1",
            "--amount",
            "495.00",
            "--on",
            "2027-07-01",
            "--reference",
            "HOLD-1",
        )
        == 0
    )
    assert "reconciled=True" in capsys.readouterr().out
    assert cli("events", "booking-status", "EV-1", "--status", "confirmed") == 0
    assert "status=confirmed" in capsys.readouterr().out
    assert cli("events", "booking-conflicts", "EV-1") == 0
    capsys.readouterr()


def test_negative_answers_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_collected(cli)
    capsys.readouterr()
    # Harm on the count variance is the negative answer.
    assert cli("events", "count-variance", "EV-1") == 1
    out = capsys.readouterr().out
    assert "damage_charges_cents=32.50" in out
    assert "loss_charges_cents=114.00" in out
    # The late collection window makes the board negative.
    assert cli("events", "window-board", "--venue", "FEST", "--on", "2027-07-11") == 1
    assert "late_minutes=40" in capsys.readouterr().out
    # Collected but unsettled: overview is negative.
    assert (
        cli(
            "events",
            "overview",
            "--period-start",
            "2027-07-01T00:00",
            "--period-end",
            "2027-08-01T00:00",
        )
        == 1
    )
    assert "collected_unsettled=1" in capsys.readouterr().out
    # Reconciled deposit statement and settlement are positive.
    assert cli("events", "deposit-statement", "EV-1") == 0
    capsys.readouterr()


def test_towel_depth_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("events", "towel-depth", "GYM-TOWELS", "--on", "2027-07-12") == 1
    out = capsys.readouterr().out
    assert "required_depth=2126" in out
    assert "shortfall=1126" in out
    assert (
        cli(
            "events",
            "towel-snapshot",
            "GYM-TOWELS",
            "--on",
            "2027-07-11",
            "--members",
            "1200",
            "--visits",
            "400",
            "--towels-used",
            "700",
        )
        == 0
    )
    assert "variance_bps=1667" in capsys.readouterr().out
    assert cli("events", "towel-depth", "GYM-TOWELS", "--on", "2027-07-12") == 1
    assert "required_depth=2551" in capsys.readouterr().out


def test_settlement_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_collected(cli)
    capsys.readouterr()
    assert (
        cli(
            "events",
            "settlement-generate",
            "--code",
            "SET-1",
            "--booking",
            "EV-1",
            "--on",
            "2027-07-12",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "total_charges_cents=331.50" in out
    # Generator cannot finalise; deposit still held blocks reviewer too.
    assert cli("events", "settlement-finalise", "SET-1", "--on", "2027-07-13") == 2
    capsys.readouterr()
    assert (
        cli(
            "events",
            "deposit-forfeit",
            "EV-1",
            "--amount",
            "171.50",
            "--on",
            "2027-07-12",
            "--reference",
            "F1",
            "--reason",
            "graded harm and late fee",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "events",
            "deposit-release",
            "EV-1",
            "--amount",
            "323.50",
            "--on",
            "2027-07-12",
            "--reference",
            "R1",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("events", "settlement-finalise", "SET-1", "--on", "2027-07-13", actor="rue") == 0
    out = capsys.readouterr().out
    assert "balance_due_cents=160.00" in out
    assert cli("events", "settlement-show", "SET-1") == 0
    capsys.readouterr()
    assert cli("events", "booking-show", "EV-1") == 0
    assert "status=settled" in capsys.readouterr().out


def test_count_record_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "events",
        "booking-add",
        "--code",
        "EV-1",
        "--venue",
        "FEST",
        "--customer",
        "FEST-01",
        "--package",
        "FEST-PACK",
        "--title",
        "Riverside Live",
        "--starts-at",
        "2027-07-10T12:00",
        "--ends-at",
        "2027-07-10T23:00",
        "--attendance",
        "250",
    )
    cli.ok(
        "events",
        "deposit-hold",
        "EV-1",
        "--amount",
        "495.00",
        "--on",
        "2027-07-01",
        "--reference",
        "HOLD-1",
    )
    cli.ok("events", "booking-status", "EV-1", "--status", "confirmed")
    cli.ok(
        "events",
        "window-plan",
        "--code",
        "WIN-D1",
        "--booking",
        "EV-1",
        "--kind",
        "delivery",
        "--window-start",
        "2027-07-10T08:00",
        "--window-end",
        "2027-07-10T10:00",
    )
    cli.ok(
        "events",
        "window-status",
        "WIN-D1",
        "--status",
        "completed",
        "--actual-at",
        "2027-07-10T09:30",
    )
    assert (
        cli(
            "events",
            "count-record",
            "--code",
            "CNT-D1",
            "--booking",
            "EV-1",
            "--phase",
            "delivery",
            "--counted-at",
            "2027-07-10T09:45",
            "--lines",
            "TOWEL-E=100:0:0,SHEET-E=25:0:0,NAPKIN-E=240:0:0",
        )
        == 0
    )
    assert "phase=delivery" in capsys.readouterr().out
    # Malformed count spec is unusable input.
    assert (
        cli(
            "events",
            "count-record",
            "--code",
            "CNT-X",
            "--booking",
            "EV-1",
            "--phase",
            "mid_event",
            "--counted-at",
            "2027-07-10T18:00",
            "--lines",
            "TOWEL-E=100",
        )
        == 2
    )
    capsys.readouterr()


def test_unusable_input_exit_2(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("events", "venue-show", "NOPE") == 2
    capsys.readouterr()
    assert (
        cli(
            "events",
            "venue-add",
            "--code",
            "X1",
            "--name",
            "x",
            "--kind",
            "castle",
            "--capacity",
            "100",
        )
        == 2
    )
    capsys.readouterr()
    # No actor on a mutation is exit 2, never an anonymous write.
    assert (
        cli(
            "events",
            "venue-add",
            "--code",
            "X2",
            "--name",
            "x",
            "--kind",
            "stadium",
            "--capacity",
            "100",
            actor=None,
        )
        == 2
    )
    capsys.readouterr()
    # Fractional cents are refused, not rounded.
    assert (
        cli(
            "events",
            "deposit-hold",
            "EV-1",
            "--amount",
            "10.005",
            "--on",
            "2027-07-01",
            "--reference",
            "H1",
        )
        == 2
    )
    capsys.readouterr()


def test_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_collected(cli)
    capsys.readouterr()
    assert cli("--json", "events", "deposit-statement", "EV-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["holds_cents"] == 49_500
    assert payload["ledger_held_cents"] == 49_500
    assert payload["reconciled"] is True
    assert cli("--json", "events", "booking-show", "EV-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "collected"
    assert payload["rental_total_cents"] == 16_000
    assert len(payload["lines"]) == 3


def test_remaining_leaves_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "events",
            "venue-add",
            "--code",
            "SPA1",
            "--name",
            "Hill Spa",
            "--kind",
            "spa",
            "--capacity",
            "300",
            "--late-fee",
            "10.00",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "events",
            "venue-hold-add",
            "--code",
            "HOLD-1",
            "--venue",
            "FEST",
            "--kind",
            "maintenance",
            "--starts-at",
            "2027-07-12T00:00",
            "--ends-at",
            "2027-07-13T00:00",
            "--reason",
            "turf repair",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "events",
            "venue-calendar",
            "--venue",
            "FEST",
            "--period-start",
            "2027-07-01T00:00",
            "--period-end",
            "2027-08-01T00:00",
        )
        == 0
    )
    assert "HOLD-1" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "package-add",
            "--code",
            "SPA-PACK",
            "--name",
            "Spa linen",
            "--venue-kinds",
            "spa,gym",
            "--min-attendance",
            "10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        cli(
            "events",
            "package-line-add",
            "--package",
            "SPA-PACK",
            "--item",
            "TOWEL-E",
            "--qty-per-100",
            "200",
            "--unit-rental",
            "0.50",
            "--unit-deposit",
            "1.00",
        )
        == 0
    )
    capsys.readouterr()
    assert cli("events", "package-show", "SPA-PACK") == 0
    assert "TOWEL-E" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "towel-profile-add",
            "--code",
            "SPA-TOWELS",
            "--venue",
            "SPA1",
            "--item",
            "TOWEL-E",
            "--members",
            "200",
            "--visits-milli",
            "1000",
            "--towels-milli",
            "2000",
            "--peak-bps",
            "20000",
            "--peak-days",
            "sat,sun",
            "--turnaround-days",
            "2",
            "--par-stock",
            "500",
        )
        == 0
    )
    capsys.readouterr()
    # 2027-07-11 is a Sunday: peak. Daily ceil(200*1000*2000/7e6)=58,
    # peak 116, required 116*2=232 <= par 500, so exit 0.
    assert cli("events", "towel-depth", "SPA-TOWELS", "--on", "2027-07-11") == 0
    assert "required_depth=232" in capsys.readouterr().out
    assert cli("events", "venue-status", "SPA1", "--status", "suspended") == 0
    capsys.readouterr()
    assert cli("events", "booking-list") == 0
    assert "(none)" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "venue-utilisation",
            "--venue",
            "FEST",
            "--period-start",
            "2027-07-10T00:00",
            "--period-end",
            "2027-07-11T00:00",
        )
        == 0
    )
    assert "utilisation_bps=0" in capsys.readouterr().out


def test_calendar_conflict_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    seeded(db)
    db.close()
    capsys.readouterr()
    cli.ok(
        "events",
        "booking-add",
        "--code",
        "EV-1",
        "--venue",
        "FEST",
        "--customer",
        "FEST-01",
        "--package",
        "FEST-PACK",
        "--title",
        "Riverside Live",
        "--starts-at",
        "2027-07-10T12:00",
        "--ends-at",
        "2027-07-10T23:00",
        "--attendance",
        "250",
    )
    cli.ok(
        "events",
        "deposit-hold",
        "EV-1",
        "--amount",
        "495.00",
        "--on",
        "2027-07-01",
        "--reference",
        "HOLD-1",
    )
    cli.ok("events", "booking-status", "EV-1", "--status", "confirmed")
    # A second draft overlapping the live event conflicts on its own
    # schedule check, exit 1, while the venue calendar stays clean
    # because drafts do not collide.
    cli.ok(
        "events",
        "booking-add",
        "--code",
        "EV-2",
        "--venue",
        "FEST",
        "--customer",
        "FEST-01",
        "--package",
        "FEST-PACK",
        "--title",
        "Second",
        "--starts-at",
        "2027-07-10T18:00",
        "--ends-at",
        "2027-07-11T02:00",
        "--attendance",
        "250",
    )
    capsys.readouterr()
    assert cli("events", "booking-conflicts", "EV-2") == 1
    assert "EV-1" in capsys.readouterr().out
    assert (
        cli(
            "events",
            "venue-calendar",
            "--venue",
            "FEST",
            "--period-start",
            "2027-07-01T00:00",
            "--period-end",
            "2027-08-01T00:00",
        )
        == 0
    )
    capsys.readouterr()


def test_harm_report_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_collected(cli)
    capsys.readouterr()
    assert (
        cli(
            "events",
            "harm-report",
            "--period-start",
            "2027-07-01T00:00",
            "--period-end",
            "2027-08-01T00:00",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "total_charges_cents=146.50" in out
    assert "TOWEL-E" in out
    assert (
        cli(
            "events",
            "harm-report",
            "--period-start",
            "2028-01-01T00:00",
            "--period-end",
            "2028-02-01T00:00",
        )
        == 0
    )
    capsys.readouterr()
