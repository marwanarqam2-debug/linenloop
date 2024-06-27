"""Catering CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli


def seed_cli(cli: Cli) -> None:
    cli.ok("customer", "add", "--code", "RST-01", "--name", "Bistro One", "--kind", "restaurant")
    cli.ok(
        "site",
        "add",
        "--customer",
        "RST-01",
        "--code",
        "main",
        "--name",
        "Main",
        "--window-start",
        "06:00",
        "--window-end",
        "09:00",
    )
    for code, name, category, rental, replacement in (
        ("TBL-1", "Tablecloth", "tablecloth", "1.20", "30.00"),
        ("NAP-1", "Napkin", "napkin", "0.25", "6.00"),
        ("KIT-1", "Kitchen cloth", "towel", "0.40", "9.00"),
        ("JKT-1", "Chef jacket", "uniform", "3.50", "80.00"),
    ):
        cli.ok(
            "item",
            "add",
            "--code",
            code,
            "--name",
            name,
            "--category",
            category,
            "--rental",
            rental,
            "--replacement",
            replacement,
        )
    cli.ok(
        "catering",
        "programme-add",
        "PROG-1",
        "--customer",
        "RST-01",
        "--site",
        "main",
        "--name",
        "Daily service",
        "--style",
        "casual",
        "--covers",
        "100",
        "--par-days",
        "3",
        "--weekdays",
        "mon,tue,wed,thu,fri,sat",
        "--starts-on",
        "2027-01-04",
    )
    cli.ok(
        "catering",
        "programme-line-set",
        "PROG-1",
        "--item",
        "TBL-1",
        "--role",
        "table",
        "--milli-per-cover",
        "500",
        "--buffer-bps",
        "1000",
    )
    cli.ok(
        "catering",
        "programme-line-set",
        "PROG-1",
        "--item",
        "NAP-1",
        "--role",
        "table",
        "--milli-per-cover",
        "1500",
        "--buffer-bps",
        "0",
    )
    cli.ok(
        "catering",
        "programme-line-set",
        "PROG-1",
        "--item",
        "KIT-1",
        "--role",
        "kitchen",
        "--milli-per-cover",
        "800",
        "--buffer-bps",
        "500",
    )
    cli.ok("catering", "programme-status", "PROG-1", "--status", "active")


def test_programme_and_service_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli(cli)
    capsys.readouterr()
    assert cli("catering", "programme-par", "PROG-1") == 0
    out = capsys.readouterr().out
    assert "par_total_pieces=867" in out
    assert "daily_cost_cents=411.30" in out
    # Under-issued against expectation is a finding, exit 1.
    assert (
        cli(
            "catering",
            "service-day-record",
            "SD-1",
            "--programme",
            "PROG-1",
            "--on",
            "2027-01-04",
            "--covers",
            "100",
            "--issued",
            "190",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        cli(
            "catering",
            "service-day-close",
            "SD-1",
            "--soiled",
            "188",
            "--clean",
            "0",
            "--missing",
            "2",
        )
        == 1
    )
    capsys.readouterr()
    # Unusable input: unknown programme, exit 2.
    assert cli("catering", "programme-show", "NOPE") == 2
    capsys.readouterr()
    # Blank actor on a mutation is refused, exit 2.
    assert (
        cli(
            "catering",
            "programme-covers",
            "PROG-1",
            "--covers",
            "110",
            "--reason",
            "growth",
            actor=None,
        )
        == 2
    )


def test_chef_and_hygiene_exit_codes(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli(cli)
    cli.ok(
        "wearer",
        "add",
        "--code",
        "W-ANA",
        "--customer",
        "RST-01",
        "--name",
        "Ana",
        "--site",
        "main",
    )
    cli.ok(
        "catering",
        "chef-assign",
        "CHEF-1",
        "--customer",
        "RST-01",
        "--site",
        "main",
        "--wearer",
        "W-ANA",
        "--item",
        "JKT-1",
        "--role",
        "head_chef",
        "--size",
        "M",
        "--sets",
        "5",
        "--cycle-days",
        "7",
        "--starts-on",
        "2027-01-04",
        "--personalisation",
        "Ana - Head Chef",
        "--programme",
        "PROG-1",
    )
    capsys.readouterr()
    assert cli("catering", "chef-overdue", "--as-of", "2027-01-20") == 1
    capsys.readouterr()
    assert (
        cli(
            "catering",
            "chef-exchange",
            "CHEF-1",
            "--on",
            "2027-01-20",
            "--soiled",
            "4",
            "--clean",
            "5",
        )
        == 1
    )  # one set missing
    capsys.readouterr()
    cli.ok(
        "catering",
        "hygiene-audit-add",
        "HYG-1",
        "--customer",
        "RST-01",
        "--site",
        "main",
        "--auditor",
        "Ivy",
        "--scheduled-on",
        "2027-02-01",
        "--threshold-bps",
        "8000",
        "--programme",
        "PROG-1",
    )
    cli.ok(
        "catering",
        "hygiene-item-add",
        "HYG-1",
        "--category",
        "storage",
        "--label",
        "Clean linen separated",
        "--max-points",
        "40",
        "--critical",
    )
    cli.ok(
        "catering",
        "hygiene-item-add",
        "HYG-1",
        "--category",
        "handling",
        "--label",
        "Soiled bags sealed",
        "--max-points",
        "60",
    )
    cli.ok("catering", "hygiene-start", "HYG-1", "--on", "2027-02-01")
    capsys.readouterr()
    # Item ids are 1 and 2 in a fresh database.
    cli.ok("catering", "hygiene-score", "HYG-1", "--item-id", "1", "--score", "40")
    cli.ok(
        "catering",
        "hygiene-score",
        "HYG-1",
        "--item-id",
        "2",
        "--score",
        "35",
        "--evidence",
        "two bags open",
    )
    capsys.readouterr()
    # 75/100 against an 8000 threshold: conditional, exit 1.
    assert cli("catering", "hygiene-complete", "HYG-1", "--on", "2027-02-01") == 1
    out = capsys.readouterr().out
    assert "outcome=conditional" in out


def test_group_billing_and_reports_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed_cli(cli)
    cli.ok("customer", "add", "--code", "RST-02", "--name", "Bistro Two", "--kind", "restaurant")
    cli.ok(
        "site",
        "add",
        "--customer",
        "RST-02",
        "--code",
        "north",
        "--name",
        "North",
        "--window-start",
        "06:00",
        "--window-end",
        "09:00",
    )
    cli.ok(
        "catering",
        "programme-add",
        "PROG-2",
        "--customer",
        "RST-02",
        "--site",
        "north",
        "--name",
        "North service",
        "--style",
        "cafe",
        "--covers",
        "50",
        "--par-days",
        "2",
        "--weekdays",
        "mon,tue,wed,thu,fri",
        "--starts-on",
        "2027-01-04",
    )
    cli.ok(
        "catering",
        "programme-line-set",
        "PROG-2",
        "--item",
        "TBL-1",
        "--role",
        "table",
        "--milli-per-cover",
        "500",
        "--buffer-bps",
        "0",
    )
    cli.ok(
        "catering",
        "programme-line-set",
        "PROG-2",
        "--item",
        "NAP-1",
        "--role",
        "table",
        "--milli-per-cover",
        "1000",
        "--buffer-bps",
        "0",
    )
    cli.ok("catering", "programme-status", "PROG-2", "--status", "active")
    cli.ok(
        "catering",
        "group-add",
        "GRP-1",
        "--name",
        "Bistro group",
        "--billing-customer",
        "RST-01",
        "--fixed-fee",
        "100.00",
    )
    cli.ok(
        "catering",
        "group-member-add",
        "GRP-1",
        "--customer",
        "RST-01",
        "--site",
        "main",
        "--share-bps",
        "6000",
        "--joined-on",
        "2027-01-01",
    )
    capsys.readouterr()
    # Shares incomplete: group-show is a finding, split preview unusable.
    assert cli("catering", "group-show", "GRP-1") == 1
    capsys.readouterr()
    assert cli("catering", "group-split-preview", "GRP-1", "--amount", "10.00") == 2
    capsys.readouterr()
    cli.ok(
        "catering",
        "group-member-add",
        "GRP-1",
        "--customer",
        "RST-02",
        "--site",
        "north",
        "--share-bps",
        "4000",
        "--joined-on",
        "2027-01-01",
    )
    cli.ok(
        "catering",
        "billing-run-create",
        "BILL-1",
        "--group",
        "GRP-1",
        "--period-start",
        "2027-01-04",
        "--period-end",
        "2027-01-10",
        "--discount-bps",
        "500",
    )
    capsys.readouterr()
    assert cli("--json", "catering", "billing-run-show", "BILL-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total_cents"] == 284816
    assert payload["reconciled"] is True
    cli.ok("catering", "billing-run-finalise", "BILL-1")
    capsys.readouterr()
    # Scorecard flags the missing hygiene audit: exit 1.
    assert (
        cli(
            "catering",
            "site-scorecard",
            "--customer",
            "RST-01",
            "--site",
            "main",
            "--period-start",
            "2027-01-01",
            "--period-end",
            "2027-01-31",
        )
        == 1
    )
