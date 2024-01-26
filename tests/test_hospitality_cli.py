"""Hospitality CLI leaves, exit codes, health and export wiring."""

from __future__ import annotations

import json

import pytest

from conftest import ACTOR, Cli
from hospitality_seed import seed_cli_hotel, seed_forecast, seed_hotel
from linenloop.db import Database
from linenloop.export_spec_hospitality import TABLES
from linenloop.health_hospitality import hospitality_health_checks
from linenloop.hospitality_reports import hospitality_digest
from linenloop.migrations_hospitality import HOSPITALITY_MIGRATIONS


def _forecast_cli(cli: Cli) -> None:
    cli.ok(
        "hospitality",
        "forecast-create",
        "FC-1",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--plant",
        "NORTH",
        "--name",
        "March",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-01",
        "--source",
        "manual",
        "--confidence-bps",
        "8000",
    )
    cli.ok(
        "hospitality",
        "forecast-line",
        "FC-1",
        "--room-type",
        "RT-STD",
        "--stay-date",
        "2027-03-01",
        "--occupied-rooms",
        "80",
        "--arrivals",
        "20",
        "--departures",
        "10",
        "--guests",
        "120",
        "--changeover-bps",
        "5000",
    )
    cli.ok("hospitality", "forecast-publish", "FC-1")


def test_occupancy_cli_flow_and_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli_hotel(cli)
    _forecast_cli(cli)
    cli.ok("hospitality", "forecast-list", "--status", "published")
    cli.ok("hospitality", "forecast-show", "FC-1")
    cli.ok("hospitality", "demand-derive", "DEM-1", "--forecast", "FC-1")
    # No stock held: peak demand 80 sheets is a shortage, exit 1.
    assert cli("hospitality", "demand-shortages", "DEM-1") == 1
    # Variance with no actual recorded is a negative answer, exit 1.
    assert cli("hospitality", "forecast-variance", "FC-1") == 1
    cli.ok(
        "hospitality",
        "actual-record",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--room-type",
        "RT-STD",
        "--stay-date",
        "2027-03-01",
        "--occupied-rooms",
        "78",
        "--arrivals",
        "18",
        "--departures",
        "12",
        "--guests",
        "115",
        "--source",
        "night_audit",
    )
    assert cli("hospitality", "forecast-variance", "FC-1") == 0
    cli.ok(
        "hospitality",
        "actual-correct",
        "--room-type",
        "RT-STD",
        "--stay-date",
        "2027-03-01",
        "--occupied-rooms",
        "80",
        "--guests",
        "118",
        "--reason",
        "late check-ins",
    )
    assert (
        cli(
            "hospitality",
            "forecast-accuracy",
            "--customer",
            "HTL-01",
            "--site",
            "north",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-01",
        )
        == 0
    )
    cli.ok("hospitality", "forecast-revise", "FC-1", "--new-code", "FC-2")
    assert cli("hospitality", "forecast-show", "NOPE") == 2
    assert (
        cli(
            "hospitality",
            "forecast-create",
            "FC-3",
            "--customer",
            "HTL-01",
            "--site",
            "north",
            "--plant",
            "NORTH",
            "--name",
            "Bad",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-01",
            "--source",
            "manual",
            "--confidence-bps",
            "10001",
        )
        == 2
    )
    capsys.readouterr()


def test_event_cli_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli_hotel(cli)
    cli.ok(
        "item",
        "add",
        "--code",
        "NAP",
        "--name",
        "Napkin",
        "--category",
        "napkin",
        "--rental",
        "0.25",
        "--replacement",
        "3.00",
        "--weight-grams",
        "50",
    )
    cli.ok(
        "hospitality",
        "package-create",
        "PKG-1",
        "--name",
        "Wedding",
        "--kind",
        "wedding",
        "--base-price",
        "5.00",
        "--min-guests",
        "50",
        "--max-guests",
        "300",
        "--setup-fee",
        "100.00",
        "--teardown-fee",
        "80.00",
        "--damage-fee",
        "2.50",
    )
    cli.ok(
        "hospitality",
        "package-line",
        "PKG-1",
        "--item",
        "NAP",
        "--qty-per-guest-milli",
        "1000",
        "--unit-price",
        "0.40",
        "--spare-bps",
        "1000",
    )
    cli.ok("hospitality", "package-show", "PKG-1")
    # Fractional cents are refused at the money boundary.
    assert (
        cli(
            "hospitality",
            "package-line",
            "PKG-1",
            "--item",
            "NAP",
            "--qty-per-guest-milli",
            "1000",
            "--unit-price",
            "0.405",
            "--spare-bps",
            "1000",
        )
        == 2
    )
    cli.ok(
        "hospitality",
        "event-create",
        "EV-1",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--plant",
        "NORTH",
        "--name",
        "Wedding",
        "--kind",
        "wedding",
        "--venue",
        "Ballroom",
        "--starts-at",
        "2027-04-10T18:00",
        "--ends-at",
        "2027-04-10T23:00",
        "--setup-at",
        "2027-04-10T14:00",
        "--teardown-at",
        "2027-04-11T01:00",
        "--guests",
        "100",
        "--package",
        "PKG-1",
    )
    cli.ok("hospitality", "event-list", "--status", "draft")
    cli.ok("hospitality", "event-show", "EV-1")
    cli.ok("hospitality", "event-confirm", "EV-1", "--crew-size", "3")
    cli.ok("hospitality", "event-tasks", "--event", "EV-1")
    cli.ok("hospitality", "event-advance", "EV-1", "--to", "setup")
    cli.ok("hospitality", "event-deliver", "EV-1", "--item", "NAP", "--quantity", "110")
    cli.ok("hospitality", "event-advance", "EV-1", "--to", "in_service")
    cli.ok(
        "hospitality",
        "event-return",
        "EV-1",
        "--item",
        "NAP",
        "--returned",
        "100",
        "--damaged",
        "4",
        "--lost",
        "2",
    )
    cli.ok("hospitality", "event-advance", "EV-1", "--to", "teardown")
    assert cli("hospitality", "event-outstanding") == 1
    assert cli("hospitality", "event-advance", "EV-1", "--to", "completed") == 2

    capsys.readouterr()
    assert (
        cli("--json", "hospitality", "event-tasks", "--event", "EV-1", "--status", "pending") == 0
    )
    tasks = json.loads(capsys.readouterr().out)
    for task in tasks:
        if task["kind"] in ("teardown", "collection"):
            cli.ok("hospitality", "task-done", task["code"])
    cli.ok("hospitality", "event-advance", "EV-1", "--to", "completed", "--declare-unreturned-lost")
    assert cli("hospitality", "event-outstanding") == 0
    cli.ok(
        "hospitality",
        "event-bill",
        "BILL-1",
        "--event",
        "EV-1",
        "--issued-on",
        "2027-04-12",
        "--due-days",
        "14",
        "--tax-bps",
        "0",
    )
    cli.ok("hospitality", "bill-show", "BILL-1")
    # Base 500.00 + fees 180.00 + rental 44.00 + loss 18.00
    # + damage 10.00 = 752.00.
    assert (
        cli(
            "hospitality",
            "bill-pay",
            "BILL-1",
            "--amount",
            "751.00",
            "--paid-on",
            "2027-04-20",
            "--method",
            "card",
        )
        == 2
    )
    cli.ok(
        "hospitality",
        "bill-pay",
        "BILL-1",
        "--amount",
        "752.00",
        "--paid-on",
        "2027-04-20",
        "--method",
        "card",
    )
    assert cli("hospitality", "bill-void", "BILL-1", "--reason", "paid already", actor="pat") == 2


def test_event_cli_billing_and_cancel(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli_hotel(cli)
    cli.ok(
        "hospitality",
        "event-create",
        "EV-9",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--plant",
        "NORTH",
        "--name",
        "Meeting",
        "--kind",
        "meeting",
        "--venue",
        "Room 1",
        "--starts-at",
        "2027-04-10T09:00",
        "--ends-at",
        "2027-04-10T10:00",
        "--setup-at",
        "2027-04-10T08:00",
        "--teardown-at",
        "2027-04-10T11:00",
        "--guests",
        "10",
        "--setup-fee",
        "20.00",
    )
    cli.ok(
        "hospitality",
        "event-line",
        "EV-9",
        "--item",
        "TWL-B",
        "--quantity",
        "10",
        "--unit-price",
        "0.90",
    )
    cli.ok("hospitality", "event-confirm", "EV-9")
    cli.ok("hospitality", "event-cancel", "EV-9", "--on", "2027-03-01", "--reason", "postponed")
    assert (
        cli(
            "hospitality",
            "event-bill",
            "BILL-9",
            "--event",
            "EV-9",
            "--issued-on",
            "2027-04-12",
            "--due-days",
            "14",
            "--tax-bps",
            "1000",
        )
        == 2
    )
    capsys.readouterr()


def test_towel_and_season_cli(cli: Cli) -> None:
    seed_cli_hotel(cli)
    cli.ok(
        "hospitality",
        "towel-programme-create",
        "SPA-1",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--plant",
        "NORTH",
        "--name",
        "Spa",
        "--kind",
        "spa",
        "--max-loss-bps",
        "300",
        "--expected-daily-issues",
        "40",
        "--exchange-cadence-days",
        "1",
        "--starts-on",
        "2027-03-01",
    )
    cli.ok(
        "hospitality",
        "towel-pool-item",
        "SPA-1",
        "--item",
        "TWL-B",
        "--allocated-qty",
        "200",
        "--min-clean",
        "50",
    )
    cli.ok(
        "hospitality",
        "towel-point-create",
        "SPA-DESK",
        "--programme",
        "SPA-1",
        "--name",
        "Spa desk",
        "--location",
        "Level 1",
        "--capacity-pieces",
        "200",
        "--opened-on",
        "2027-03-01",
    )
    cli.ok("hospitality", "towel-programme-status", "SPA-1", "--to", "active")
    cli.ok(
        "hospitality",
        "towel-exchange",
        "--point",
        "SPA-DESK",
        "--item",
        "TWL-B",
        "--on",
        "2027-03-02",
        "--clean-issued",
        "100",
        "--soiled-returned",
        "0",
        "--damaged-returned",
        "0",
        "--lost-reported",
        "0",
        "--guests-served",
        "80",
    )
    cli.ok(
        "hospitality",
        "towel-exchange",
        "--point",
        "SPA-DESK",
        "--item",
        "TWL-B",
        "--on",
        "2027-03-03",
        "--clean-issued",
        "60",
        "--soiled-returned",
        "90",
        "--damaged-returned",
        "5",
        "--lost-reported",
        "5",
        "--guests-served",
        "50",
    )
    assert cli("hospitality", "towel-balances", "SPA-1") == 1
    assert (
        cli(
            "hospitality",
            "towel-loss",
            "--period-start",
            "2027-03-01",
            "--period-end",
            "2027-03-31",
        )
        == 1
    )
    cli.ok(
        "hospitality",
        "towel-replenish",
        "SPA-1",
        "--item",
        "TWL-B",
        "--kind",
        "collect_soiled",
        "--quantity",
        "90",
        "--on",
        "2027-03-03",
    )
    cli.ok(
        "hospitality",
        "towel-count",
        "SPA-1",
        "--item",
        "TWL-B",
        "--on",
        "2027-03-04",
        "--counted-clean",
        "40",
        "--counted-in-use",
        "60",
        "--counted-soiled",
        "0",
    )
    # The counter cannot decide their own count.
    assert cli("hospitality", "towel-count-decide", "CNT-0001", "--decision", "approve") == 2
    cli.ok("hospitality", "towel-count-decide", "CNT-0001", "--decision", "approve", actor="pat")
    cli.ok(
        "hospitality",
        "season-create",
        "PEAK-27",
        "--plant",
        "NORTH",
        "--name",
        "Peak",
        "--kind",
        "peak",
        "--starts-on",
        "2027-03-01",
        "--ends-on",
        "2027-03-31",
        "--demand-multiplier-bps",
        "12000",
    )
    cli.ok(
        "hospitality",
        "season-role",
        "PEAK-27",
        "--role",
        "washer_operator",
        "--pieces-per-hour",
        "100",
        "--share-bps",
        "10000",
        "--min-staff",
        "1",
        "--max-staff",
        "10",
        "--shift-minutes",
        "480",
        "--hourly-cost",
        "20.00",
    )
    cli.ok("hospitality", "season-status", "PEAK-27", "--to", "active")
    cli.ok(
        "hospitality",
        "staffing-plan-create",
        "PLAN-1",
        "--profile",
        "PEAK-27",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-03",
        "--base-pieces-per-day",
        "1000",
        "--base-grams-per-day",
        "400000",
    )
    cli.ok("hospitality", "staffing-plan-derive", "PLAN-1")
    assert cli("hospitality", "staffing-gaps", "PLAN-1") == 1
    assert cli("hospitality", "staffing-plan-advance", "PLAN-1", "--to", "approved") == 2
    cli.ok("hospitality", "staffing-plan-advance", "PLAN-1", "--to", "approved", actor="pat")
    cli.ok("hospitality", "staffing-plan-advance", "PLAN-1", "--to", "published")
    assert cli("hospitality", "digest", "--as-of", "2027-03-03", "--plant", "NORTH") == 1


def test_task_leaves_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli_hotel(cli)
    cli.ok(
        "hospitality",
        "event-create",
        "EV-1",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--plant",
        "NORTH",
        "--name",
        "Gala",
        "--kind",
        "gala",
        "--venue",
        "Ballroom",
        "--starts-at",
        "2027-04-10T18:00",
        "--ends-at",
        "2027-04-10T23:00",
        "--setup-at",
        "2027-04-10T14:00",
        "--teardown-at",
        "2027-04-11T01:00",
        "--guests",
        "50",
    )
    cli.ok(
        "hospitality",
        "event-line",
        "EV-1",
        "--item",
        "TWL-B",
        "--quantity",
        "50",
        "--unit-price",
        "0.90",
    )
    cli.ok("hospitality", "event-confirm", "EV-1")
    capsys.readouterr()
    assert cli("--json", "hospitality", "event-tasks", "--event", "EV-1") == 0
    tasks = json.loads(capsys.readouterr().out)
    assert len(tasks) == 4
    setup = next(task for task in tasks if task["kind"] == "setup")
    cli.ok(
        "hospitality",
        "task-reschedule",
        setup["code"],
        "--scheduled-at",
        "2027-04-10T13:00",
        "--reason",
        "early access",
    )
    cli.ok("hospitality", "task-done", setup["code"])
    assert cli("hospitality", "task-done", setup["code"]) == 2


def test_health_checks_clean_and_warn(db: Database) -> None:
    seed_hotel(db)
    seed_forecast(db)
    tables = {
        row["name"] for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = hospitality_health_checks(db, tables)
    assert len(checks) == 16
    assert all(check["status"] == "ok" for check in checks)
    # A pool below minimum clean is a warning, not a failure.
    from hospitality_seed import seed_towel_programme
    from linenloop import towel_exchanges

    seed_towel_programme(db)
    towel_exchanges.record_exchange(db, ACTOR, "SPA-DESK", "TWL-B", "2027-03-02", 160, 0, 0, 0, 100)
    checks = hospitality_health_checks(db, tables)
    by_name = {check["name"]: check for check in checks}
    assert by_name["towel_pool_below_min_clean"]["status"] == "warn"
    assert by_name["towel_pool_conservation"]["status"] == "ok"


def test_migration_and_export_shape(db: Database) -> None:
    assert [version for version, _script in HOSPITALITY_MIGRATIONS] == [41]
    assert len(TABLES) == 23
    for table, columns in TABLES.items():
        actual = [row["name"] for row in db.query(f"PRAGMA table_info({table})")]
        assert list(columns) == actual, table


def test_digest_alerts_and_quiet(db: Database) -> None:
    seed_hotel(db)
    quiet = hospitality_digest(db, "2027-03-01", plant_code="NORTH")
    assert quiet["alerts"] == []
    assert quiet["occupancy_demand_pieces"] == 0
    seed_forecast(db)
    digest = hospitality_digest(db, "2027-03-01", horizon_days=3, plant_code="NORTH")
    assert digest["published_forecasts"] == 1
    assert digest["occupancy_demand_pieces"] == 545
    assert digest["alerts"] == []
