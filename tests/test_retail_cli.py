"""Retail CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import pytest

from conftest import Cli
from linenloop.db import Database
from retail_seed import paid_order


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    paid_order(db)
    db.close()


def test_full_consumer_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli("init") == 0
    capsys.readouterr()
    cli.ok("retail", "store-add", "--code", "NORTH", "--name", "Northgate", "--tax-bps", "800")
    cli.ok(
        "retail",
        "machine-add",
        "--code",
        "W1",
        "--store",
        "NORTH",
        "--kind",
        "washer",
        "--capacity-grams",
        "9000",
        "--cycle-price",
        "4.50",
        "--cycle-minutes",
        "30",
    )
    cli.ok(
        "retail",
        "till-open",
        "--code",
        "TILL-1",
        "--store",
        "NORTH",
        "--opened-on",
        "2027-01-04",
        "--float",
        "50.00",
    )
    assert (
        cli(
            "retail",
            "cycle-sale",
            "--machine",
            "W1",
            "--till",
            "TILL-1",
            "--cycles",
            "4",
            "--tender",
            "cash",
            "--on",
            "2027-01-04",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "amount_cents=18.00" in out
    assert "coins=72" in out
    cli.ok("retail", "member-add", "--code", "MIA", "--name", "Mia Chen")
    cli.ok(
        "retail",
        "plan-add",
        "--code",
        "FAMILY",
        "--name",
        "Family",
        "--price",
        "49.00",
        "--period-days",
        "30",
        "--credits",
        "10",
        "--credit-value",
        "6.00",
        "--rollover-cap",
        "3",
    )
    assert (
        cli(
            "retail",
            "subscription-add",
            "--code",
            "SUB-1",
            "--member",
            "MIA",
            "--plan",
            "FAMILY",
            "--store",
            "NORTH",
            "--started-on",
            "2027-01-04",
        )
        == 0
    )
    assert "charge_cents=49.00" in capsys.readouterr().out
    cli.ok(
        "retail",
        "order-add",
        "--code",
        "ORD-1",
        "--member",
        "MIA",
        "--store",
        "NORTH",
        "--kind",
        "wash_fold",
        "--placed-on",
        "2027-01-05",
        "--promised-on",
        "2027-01-07",
    )
    cli.ok(
        "retail",
        "order-line-add",
        "ORD-1",
        "--service",
        "wash_fold",
        "--description",
        "Two bags",
        "--qty",
        "2",
        "--unit",
        "18.00",
    )
    assert (
        cli(
            "retail",
            "order-pay",
            "ORD-1",
            "--tender",
            "credits",
            "--credits",
            "4",
            "--subscription",
            "SUB-1",
            "--on",
            "2027-01-05",
        )
        == 0
    )
    assert "amount_due_cents=14.88" in capsys.readouterr().out
    cli.ok(
        "retail",
        "order-pay",
        "ORD-1",
        "--tender",
        "cash",
        "--amount",
        "14.88",
        "--till",
        "TILL-1",
        "--on",
        "2027-01-05",
    )
    assert cli("retail", "order-show", "ORD-1") == 0
    out = capsys.readouterr().out
    assert "total_cents=38.88" in out
    assert "paid_in_full=True" in out
    assert cli("retail", "till-show", "TILL-1") == 0
    assert "expected_cash_cents=82.88" in capsys.readouterr().out
    assert cli("retail", "credit-statement", "SUB-1") == 0
    assert "credits_balance=6" in capsys.readouterr().out


def test_negative_answers_exit_1(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Close 50c short with a reason: till-show is then negative.
    cli.ok(
        "retail",
        "till-close",
        "TILL-1",
        "--counted",
        "82.38",
        "--closed-on",
        "2027-01-05",
        "--variance-reason",
        "50 short",
    )
    capsys.readouterr()
    assert cli("retail", "till-show", "TILL-1") == 1
    assert "variance_cents=-0.50" in capsys.readouterr().out
    # Overview flags the variance till.
    assert (
        cli("retail", "overview", "--period-start", "2027-01-01", "--period-end", "2027-01-31") == 1
    )
    assert "variance_tills=1" in capsys.readouterr().out
    # Machine board is clean for the seeded day.
    assert cli("retail", "machine-board", "--store", "NORTH", "--on", "2027-01-04") == 0
    capsys.readouterr()


def test_unusable_input_exit_2(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    # Fractional cents never enter.
    assert (
        cli(
            "retail",
            "till-movement",
            "TILL-1",
            "--kind",
            "drop",
            "--amount",
            "1.005",
            "--on",
            "2027-01-05",
            "--reference",
            "D-1",
        )
        == 2
    )
    capsys.readouterr()
    # Unknown member.
    assert cli("retail", "member-show", "NOPE") == 2
    capsys.readouterr()
    # Overpaying an order.
    assert (
        cli(
            "retail",
            "order-pay",
            "ORD-1",
            "--tender",
            "card",
            "--amount",
            "1.00",
            "--on",
            "2027-01-06",
            "--reference",
            "card-x",
        )
        == 2
    )
    capsys.readouterr()
    # Refund decided by its own requester.
    cli.ok(
        "retail",
        "refund-open",
        "--code",
        "RF-1",
        "--order",
        "ORD-1",
        "--kind",
        "refund",
        "--amount",
        "9.72",
        "--on",
        "2027-01-08",
        "--reason",
        "late",
    )
    capsys.readouterr()
    assert (
        cli("retail", "refund-decide", "RF-1", "--decision", "approved", "--on", "2027-01-08") == 2
    )
    capsys.readouterr()
    assert (
        cli(
            "retail",
            "refund-decide",
            "RF-1",
            "--decision",
            "approved",
            "--on",
            "2027-01-08",
            actor="rue",
        )
        == 0
    )
    capsys.readouterr()
