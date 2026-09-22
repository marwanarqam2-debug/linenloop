"""Addons CLI: text, JSON and the 0/1/2 exit contract."""

from __future__ import annotations

import json

import pytest

from addons_seed import SECOND, addons_world
from conftest import Cli
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    addons_world(db)
    db.close()


def test_seeded_world_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("addons", "listing-show", "ADD-ROUTE")
    out = capsys.readouterr().out
    assert "status=published" in out and "1.2.0" in out
    assert cli("--json", "addons", "manifest-show", "MAN-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["risk_bps"] == 4500
    assert payload["ceiling_bps"] == 5500
    cli.ok("addons", "overview", "--as-of", "2027-04-10")
    assert "ready=True" in capsys.readouterr().out
    assert cli("addons", "listing-show", "NOPE") == 2
    assert cli("addons", "report-exposure") == 0


def test_full_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "addons",
        "api-add",
        "--code",
        "API-20",
        "--version",
        "2.0",
        "--released-on",
        "2026-01-01",
    )
    cli.ok("addons", "api-move", "API-20", "--status", "stable", "--on", "2026-02-01")
    cli.ok(
        "addons",
        "listing-add",
        "--code",
        "ADD-1",
        "--title",
        "Reporter",
        "--publisher",
        "PUB-X",
        "--category",
        "reporting",
        "--tier",
        "verified",
        "--pricing-model",
        "one_off",
        "--price",
        "120.00",
    )
    cli.ok(
        "addons",
        "version-add",
        "--code",
        "ADD-1-V1",
        "--listing",
        "ADD-1",
        "--semver",
        "1.0.0",
        "--changelog",
        "First release.",
        "--api-min",
        "2.0",
        "--api-max",
        "2.0",
    )
    cli.ok("addons", "manifest-declare", "--code", "MAN-1", "--version", "ADD-1-V1")
    cli.ok(
        "addons",
        "manifest-capability",
        "--manifest",
        "MAN-1",
        "--capability",
        "read_reports",
    )
    cli.ok(
        "addons",
        "manifest-scope",
        "--manifest",
        "MAN-1",
        "--entity-kind",
        "orders",
        "--access",
        "read",
    )
    # The declarer cannot approve; exit 2, then jo can.
    assert (
        cli(
            "addons",
            "manifest-decide",
            "MAN-1",
            "--decision",
            "approved",
            "--on",
            "2027-01-20",
        )
        == 2
    )
    cli.ok(
        "addons",
        "manifest-decide",
        "MAN-1",
        "--decision",
        "approved",
        "--on",
        "2027-01-20",
        actor=SECOND,
    )
    cli.ok(
        "addons",
        "review-submit",
        "--code",
        "REV-1",
        "--version",
        "ADD-1-V1",
        "--on",
        "2027-02-01",
    )
    cli.ok("addons", "review-start", "REV-1", actor=SECOND)
    for criterion in (
        "security",
        "privacy",
        "sandbox",
        "compatibility",
        "documentation",
        "support",
        "pricing_clarity",
        "accessibility",
    ):
        cli.ok(
            "addons",
            "review-check",
            "REV-1",
            "--criterion",
            criterion,
            "--verdict",
            "pass",
            "--evidence",
            "checked",
            "--on",
            "2027-02-03",
            actor=SECOND,
        )
    cli.ok(
        "addons",
        "review-decide",
        "REV-1",
        "--decision",
        "approved",
        "--on",
        "2027-02-05",
        actor=SECOND,
    )
    cli.ok("addons", "listing-status", "ADD-1", "--status", "published")
    cli.ok(
        "addons",
        "install-add",
        "--code",
        "INS-1",
        "--version",
        "ADD-1-V1",
        "--api",
        "API-20",
        "--tenant",
        "TEN-1",
        "--site",
        "north",
        "--on",
        "2027-02-10",
    )
    cli.ok(
        "addons",
        "usage-record",
        "--code",
        "USE-1",
        "--installation",
        "INS-1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-31",
        "--calls",
        "1500",
        "--included-calls",
        "1000",
        "--unit-price",
        "0.02",
    )
    cli.ok("addons", "usage-close", "USE-1", "--on", "2027-04-01")
    cli.ok(
        "addons",
        "revenue-prepare",
        "--code",
        "SET-1",
        "--listing",
        "ADD-1",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-31",
        "--gross",
        "1000.00",
        "--refunds",
        "10.00",
    )
    cli.ok("addons", "revenue-approve", "SET-1", "--on", "2027-04-02", actor=SECOND)
    cli.ok("addons", "revenue-pay", "SET-1", "--on", "2027-04-05")
    cli.ok("addons", "compat-matrix")
    out = capsys.readouterr().out
    assert "covered=True" in out


def test_negative_answers_exit_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    # Deprecating the installed API creates exposure: exit 1.
    cli.ok(
        "addons",
        "api-move",
        "API-21",
        "--status",
        "deprecated",
        "--on",
        "2027-01-01",
        "--sunset-on",
        "2027-07-01",
        "--notice",
        "Move to 3.0.",
    )
    assert cli("addons", "report-exposure") == 1
    capsys.readouterr()
    # Suspending the pinned version makes the overview not ready.
    cli.ok(
        "addons",
        "version-suspend",
        "ADD-ROUTE-V1",
        "--on",
        "2027-04-11",
        "--reason",
        "CVE in optimiser.",
    )
    assert cli("addons", "overview", "--as-of", "2027-04-12") == 1
