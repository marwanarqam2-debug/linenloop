"""Market CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_market import market_checks
from market_seed import bid, finalised_snapshot, market_world, open_lot, peak_rule


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    market_world(db)
    db.close()


def test_pricing_flow_and_clamp_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "market",
        "rule-add",
        "--code",
        "PEAK-1",
        "--name",
        "Peak",
        "--trigger",
        "peak",
        "--min-utilisation-bps",
        "8500",
        "--max-utilisation-bps",
        "30000",
        "--multiplier-bps",
        "12500",
        "--floor-bps",
        "10000",
        "--cap-bps",
        "14000",
        "--effective-from",
        "2027-06-01",
        "--plant",
        "NORTH",
        "--max-cents",
        "220",
    )
    cli.ok("market", "rule-activate", "PEAK-1")
    cli.ok(
        "market",
        "demand-record",
        "--code",
        "DEM-1",
        "--plant",
        "NORTH",
        "--on",
        "2027-06-01",
        "--capacity-pieces",
        "10000",
        "--demanded-pieces",
        "9200",
    )
    capsys.readouterr()
    # Raw 231c clamps to the 220c cap: answered, but negative (exit 1).
    assert (
        cli(
            "market",
            "price-quote",
            "--contract",
            "C-1",
            "--item",
            "SHT-Q",
            "--on",
            "2027-06-01",
            "--quantity",
            "100",
        )
        == 1
    )
    out = capsys.readouterr().out
    assert "clamp_kind=cap" in out
    assert "final_cents=2.20" in out
    # Strict mode refuses the guardrail breach outright (exit 2).
    assert (
        cli(
            "market",
            "price-quote",
            "--contract",
            "C-1",
            "--item",
            "SHT-Q",
            "--on",
            "2027-06-01",
            "--quantity",
            "100",
            "--strict",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        cli(
            "market",
            "price-simulate",
            "--code",
            "SIM-1",
            "--contract",
            "C-1",
            "--item",
            "SHT-Q",
            "--on",
            "2027-06-01",
            "--quantity",
            "100",
        )
        == 1
    )
    cli.ok("market", "simulation-show", "SIM-1")
    cli.ok("market", "rule-list", "--status", "active")
    cli.ok("market", "demand-list", "--plant", "NORTH")


def test_auction_flow_and_below_reserve_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "market",
        "lot-add",
        "--code",
        "LOT-1",
        "--plant",
        "NORTH",
        "--slot-date",
        "2027-06-01",
        "--window-start",
        "06:00",
        "--window-end",
        "14:00",
        "--capacity-pieces",
        "5000",
        "--reserve-cents",
        "210",
        "--fee-bps",
        "250",
    )
    cli.ok("market", "lot-open", "LOT-1", "--on", "2027-05-20")
    capsys.readouterr()
    assert (
        cli(
            "market",
            "bid-place",
            "--code",
            "BID-0",
            "--lot",
            "LOT-1",
            "--customer",
            "HTL-01",
            "--quantity-pieces",
            "100",
            "--max-price-cents",
            "200",
            "--submitted-on",
            "2027-05-21",
        )
        == 2
    )
    cli.ok(
        "market",
        "bid-place",
        "--code",
        "BID-1",
        "--lot",
        "LOT-1",
        "--customer",
        "HTL-01",
        "--quantity-pieces",
        "3000",
        "--max-price-cents",
        "260",
        "--submitted-on",
        "2027-05-21",
    )
    cli.ok(
        "market",
        "bid-place",
        "--code",
        "BID-2",
        "--lot",
        "LOT-1",
        "--customer",
        "HTL-02",
        "--quantity-pieces",
        "3000",
        "--max-price-cents",
        "240",
        "--submitted-on",
        "2027-05-21",
    )
    cli.ok("market", "lot-clear", "LOT-1", "--on", "2027-05-25")
    out = capsys.readouterr().out
    assert "clearing_cents=2.40" in out
    cli.ok("market", "lot-settle", "LOT-1", "--on", "2027-05-26", "--prefix", "SET")
    cli.ok("market", "settlement-list", "--lot", "LOT-1")
    cli.ok(
        "market",
        "auction-report",
        "--period-start",
        "2027-06-01",
        "--period-end",
        "2027-06-30",
        "--plant",
        "NORTH",
    )
    cli.ok("market", "overview", "--as-of", "2027-06-01")


def test_portfolio_and_scenario_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    finalised_snapshot(db)
    db.close()
    capsys.readouterr()
    # Concentrated portfolio and action-needed candidates exit 1.
    assert cli("market", "portfolio-analyse", "PF-1") == 1
    assert cli("market", "renewal-candidates", "PF-1") == 1
    cli.ok("market", "portfolio-show", "PF-1")
    cli.ok(
        "market",
        "scenario-create",
        "--code",
        "SC-BASE",
        "--snapshot",
        "PF-1",
        "--name",
        "Base",
    )
    cli.ok(
        "market",
        "scenario-create",
        "--code",
        "SC-UP",
        "--snapshot",
        "PF-1",
        "--name",
        "Up",
        "--price-delta-bps",
        "500",
        "--drop-below-margin-bps",
        "0",
    )
    cli.ok("market", "scenario-evaluate", "SC-BASE", "--on", "2027-07-02")
    cli.ok("market", "scenario-evaluate", "SC-UP", "--on", "2027-07-02")
    capsys.readouterr()
    cli.ok("market", "scenario-compare", "SC-BASE", "--other", "SC-UP")
    out = capsys.readouterr().out
    assert "winner_code=SC-UP" in out
    cli.ok("market", "scenario-list", "--snapshot", "PF-1")


def test_overview_stranded_and_empty_clear_exit(cli: Cli) -> None:
    seed(cli)
    db = Database(cli.path)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 100, 260)
    db.close()
    assert cli("market", "overview", "--as-of", "2027-06-02") == 1
    cli.ok("market", "bid-withdraw", "BID-1")
    # Clearing with no live bids allocates nothing: exit 1.
    assert cli("market", "lot-clear", "LOT-1", "--on", "2027-06-02") == 1


def test_market_json_output(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    peak_rule(db)
    db.close()
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "market",
            "price-quote",
            "--contract",
            "C-1",
            "--item",
            "SHT-Q",
            "--on",
            "2027-06-01",
            "--quantity",
            "10",
            "--utilisation-bps",
            "9200",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["final_cents"] == 231
    assert payload["rule_code"] == "PEAK-1"


def test_health_market_checks(db: Database) -> None:
    market_world(db)
    peak_rule(db)
    open_lot(db)
    bid(db, "BID-1", "HTL-01", 3000, 260)
    finalised_snapshot(db)
    checks = market_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    # Corrupt a simulation total the domain would never write; the
    # doctor must catch it. Raw update is the point of the test.
    from conftest import ACTOR
    from linenloop import market_pricing

    market_pricing.simulate_price(db, ACTOR, "SIM-1", "C-1", "SHT-Q", "2027-06-01", 10, 9200)
    db.execute("UPDATE market_price_simulations SET total_cents = total_cents + 1")
    checks = market_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "market_simulation_totals" in failed


def test_export_spec_covers_market_tables(db: Database) -> None:
    assert EXPORT_VERSION == 71
    market_tables = {
        "market_price_rules",
        "market_demand_signals",
        "market_price_simulations",
        "market_auction_lots",
        "market_auction_bids",
        "market_auction_settlements",
        "market_portfolio_snapshots",
        "market_portfolio_lines",
        "market_scenarios",
    }
    assert market_tables <= set(TABLES)
    for table in market_tables:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
