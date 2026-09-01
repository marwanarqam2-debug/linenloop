"""Attire CLI: text, JSON and the 0/1/2 exit contract."""

from __future__ import annotations

import json

import pytest

from attire_seed import SECOND, settled_world
from conftest import Cli
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    settled_world(db)
    db.close()


def test_seeded_world_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("attire", "booking-show", "BK-1")
    out = capsys.readouterr().out
    assert "status=settled" in out and "net_cents=220.00" in out
    assert cli("--json", "attire", "ensemble-show", "PIRATE") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["complete"] is True
    assert payload["replacement_cents"] == 41_000
    cli.ok("attire", "member-show", "MEM-1", "--as-of", "2027-12-02")
    assert "credits_balance_cents=25.00" in capsys.readouterr().out
    assert cli("attire", "booking-show", "NOPE") == 2


def test_full_hire_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "attire",
        "garment-add",
        "--code",
        "GOWN-1",
        "--name",
        "Gold gown",
        "--category",
        "dress",
        "--size-label",
        "12",
        "--daily-rate",
        "90.00",
        "--replacement",
        "450.00",
        "--acquired-on",
        "2027-01-05",
        "--buffer-days",
        "2",
    )
    cli.ok(
        "attire",
        "member-add",
        "--code",
        "MEM-9",
        "--name",
        "Nia",
        "--tier",
        "silver",
        "--joined-on",
        "2027-01-01",
        "--expires-on",
        "2028-01-01",
    )
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "attire",
            "quote",
            "--starts-on",
            "2027-06-10",
            "--ends-on",
            "2027-06-11",
            "--garment",
            "GOWN-1",
            "--member",
            "MEM-9",
            "--credits",
            "10.00",
        )
        == 0
    )
    quote = json.loads(capsys.readouterr().out)
    # Base 18,000, silver discount 900, credits 1,000, net 16,100.
    assert quote["net_cents"] == 16_100
    assert quote["deposit_cents"] == 22_500
    cli.ok(
        "attire",
        "booking-add",
        "--code",
        "BK-9",
        "--customer",
        "CUST-9",
        "--starts-on",
        "2027-06-10",
        "--ends-on",
        "2027-06-11",
        "--garment",
        "GOWN-1",
        "--member",
        "MEM-9",
        "--credits",
        "10.00",
    )
    # Confirm before the deposit is held: exit 2.
    assert cli("attire", "booking-confirm", "BK-9", "--on", "2027-06-01") == 2
    cli.ok(
        "attire",
        "deposit-hold",
        "--booking",
        "BK-9",
        "--amount",
        "225.00",
        "--on",
        "2027-06-01",
    )
    cli.ok("attire", "booking-confirm", "BK-9", "--on", "2027-06-01")
    cli.ok("attire", "booking-dispatch", "BK-9", "--on", "2027-06-10")
    cli.ok("attire", "booking-return", "BK-9", "--on", "2027-06-11")
    cli.ok("attire", "deposit-settle", "BK-9", "--on", "2027-06-12")
    cli.ok("attire", "deposit-ledger", "--booking", "BK-9")
    out = capsys.readouterr().out
    assert "refunded_cents=225.00" in out and "balance_cents=0.00" in out


def test_damage_second_person_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "attire",
        "garment-add",
        "--code",
        "CAPE-1",
        "--name",
        "Velvet cape",
        "--category",
        "costume",
        "--size-label",
        "L",
        "--daily-rate",
        "40.00",
        "--replacement",
        "300.00",
        "--acquired-on",
        "2027-01-05",
    )
    cli.ok(
        "attire",
        "booking-add",
        "--code",
        "BK-C",
        "--customer",
        "CUST-3",
        "--starts-on",
        "2027-10-30",
        "--ends-on",
        "2027-10-31",
        "--garment",
        "CAPE-1",
    )
    cli.ok(
        "attire",
        "deposit-hold",
        "--booking",
        "BK-C",
        "--amount",
        "150.00",
        "--on",
        "2027-10-01",
    )
    cli.ok("attire", "booking-confirm", "BK-C", "--on", "2027-10-01")
    cli.ok("attire", "booking-dispatch", "BK-C", "--on", "2027-10-30")
    cli.ok("attire", "booking-return", "BK-C", "--on", "2027-10-31")
    cli.ok(
        "attire",
        "damage-add",
        "--code",
        "DMG-C",
        "--booking",
        "BK-C",
        "--garment",
        "CAPE-1",
        "--grade",
        "write_off",
        "--assessed-on",
        "2027-10-31",
    )
    # 30,000 charge is above the threshold: sam cannot approve.
    assert cli("attire", "damage-approve", "DMG-C", "--on", "2027-11-01") == 2
    cli.ok("attire", "damage-approve", "DMG-C", "--on", "2027-11-01", actor=SECOND)
    capsys.readouterr()
    # Charges exceed the deposit, so settlement is the negative answer.
    assert cli("attire", "deposit-settle", "BK-C", "--on", "2027-11-02") == 1
    assert "extra_due_cents=150.00" in capsys.readouterr().out


def test_fitting_and_reports_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("attire", "wearer-show", "W-1")
    assert "profile_complete=True" in capsys.readouterr().out
    assert (
        cli(
            "--json",
            "attire",
            "report-utilisation",
            "--period-start",
            "2027-05-01",
            "--period-end",
            "2027-05-31",
        )
        == 0
    )
    rows = json.loads(capsys.readouterr().out)
    dress = next(row for row in rows if row["group"] == "dress")
    assert dress["utilisation_bps"] == 968
    assert (
        cli(
            "--json",
            "attire",
            "report-revenue",
            "--period-start",
            "2027-05-01",
            "--period-end",
            "2027-05-31",
        )
        == 0
    )
    revenue = json.loads(capsys.readouterr().out)
    assert revenue["revenue_cents"] == 22_000
    # The dress cleaning is still queued: exit 1, then clear it.
    assert cli("attire", "cleaning-queue", "--as-of", "2027-05-15") == 1
    capsys.readouterr()
    cli.ok(
        "attire",
        "cleaning-move",
        "CLN-BK-1-DRESS-1",
        "--status",
        "done",
        "--on",
        "2027-05-15",
        "--cost",
        "12.00",
    )
    assert cli("attire", "cleaning-queue", "--as-of", "2027-05-15") == 0
    capsys.readouterr()
    assert cli("attire", "overview", "--as-of", "2027-05-15") == 0
    assert "ready=True" in capsys.readouterr().out


def test_overview_not_ready_exits_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    assert cli("attire", "overview", "--as-of", "2027-05-20") == 1
    out = capsys.readouterr().out
    assert "ready=False" in out and "cleaning_overdue=1" in out
