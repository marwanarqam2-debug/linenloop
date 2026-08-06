"""Bid-desk CLI: text, JSON and the 0/1/2 exit contract."""

from __future__ import annotations

import json

import pytest

from biddesk_seed import SECOND, biddesk_world, lost_review
from conftest import Cli
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    biddesk_world(db)
    db.close()


def test_library_and_pipeline_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("bid-desk", "block-show", "BLK-QUAL")
    out = capsys.readouterr().out
    assert "status=approved" in out and "BLK-QUAL-V1" in out
    assert cli("--json", "bid-desk", "opp-show", "OPP-1", "--as-of", "2027-02-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stage"] == "writing"
    assert payload["weighted_value_cents"] == 4_800_000
    assert payload["days_to_deadline"] == 28
    cli.ok("bid-desk", "scorecard-show", "SC-1")
    assert "total_score_bps=6600" in capsys.readouterr().out
    assert cli("bid-desk", "opp-show", "NOPE") == 2


def test_full_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "bid-desk",
        "block-add",
        "--code",
        "BLK-1",
        "--title",
        "Capability",
        "--category",
        "capability",
        "--owner",
        "BID-TEAM",
    )
    cli.ok(
        "bid-desk",
        "version-add",
        "--code",
        "BLK-1-V1",
        "--block",
        "BLK-1",
        "--body",
        "Two plants and forty routes.",
        "--review-on",
        "2027-06-01",
        "--expires-on",
        "2027-12-01",
    )
    # The author cannot approve; exit 2, then jo can.
    assert cli("bid-desk", "version-approve", "BLK-1-V1", "--on", "2027-01-10") == 2
    cli.ok("bid-desk", "version-approve", "BLK-1-V1", "--on", "2027-01-10", actor=SECOND)
    cli.ok(
        "bid-desk",
        "opp-add",
        "--code",
        "OPP-9",
        "--title",
        "Hotel linen",
        "--buyer",
        "BUYER-H",
        "--sector",
        "hospitality",
        "--estimated-value",
        "50000.00",
        "--contract-months",
        "24",
        "--deadline-on",
        "2027-05-01",
        "--discovered-on",
        "2027-01-05",
        "--owner",
        "BID-TEAM",
        "--win-probability-bps",
        "3000",
    )
    cli.ok("bid-desk", "opp-move", "OPP-9", "--stage", "qualifying")
    cli.ok(
        "bid-desk",
        "scorecard-add",
        "--code",
        "SC-9",
        "--opportunity",
        "OPP-9",
        "--threshold-bps",
        "6000",
    )
    for criterion, weight, score in (
        ("capability", "3000", "8000"),
        ("margin", "2500", "7000"),
        ("capacity", "2000", "6000"),
        ("competition", "2500", "5000"),
    ):
        cli.ok(
            "bid-desk",
            "criterion-add",
            "--scorecard",
            "SC-9",
            "--criterion",
            criterion,
            "--weight-bps",
            weight,
            "--score-bps",
            score,
            "--evidence",
            "checked",
        )
    cli.ok("bid-desk", "scorecard-score", "SC-9")
    cli.ok(
        "bid-desk",
        "scorecard-decide",
        "SC-9",
        "--decision",
        "bid",
        "--on",
        "2027-01-20",
        "--rationale",
        "Good fit",
        actor=SECOND,
    )
    cli.ok(
        "bid-desk",
        "checklist-add",
        "--code",
        "CHK-9",
        "--opportunity",
        "OPP-9",
        "--deadline-on",
        "2027-04-25",
    )
    for title, kind in (("Price", "pricing"), ("Signed", "signature")):
        cli.ok(
            "bid-desk",
            "item-add",
            "--checklist",
            "CHK-9",
            "--title",
            title,
            "--kind",
            kind,
            "--owner",
            "BID-TEAM",
            "--due-on",
            "2027-04-20",
        )
    cli.ok(
        "bid-desk",
        "item-add",
        "--checklist",
        "CHK-9",
        "--title",
        "Capability answer",
        "--kind",
        "library",
        "--owner",
        "BID-TEAM",
        "--due-on",
        "2027-04-20",
        "--version",
        "BLK-1-V1",
    )
    cli.ok("bid-desk", "checklist-move", "CHK-9", "--status", "in_progress")
    for title in ("Price", "Signed", "Capability answer"):
        cli.ok(
            "bid-desk",
            "item-move",
            "--checklist",
            "CHK-9",
            "--title",
            title,
            "--status",
            "done",
            "--on",
            "2027-04-18",
            "--evidence",
            "filed",
        )
    cli.ok(
        "bid-desk",
        "checklist-move",
        "CHK-9",
        "--status",
        "ready",
        "--on",
        "2027-04-21",
        actor=SECOND,
    )
    cli.ok(
        "bid-desk",
        "checklist-submit",
        "CHK-9",
        "--on",
        "2027-04-22",
        "--portal-ref",
        "PORTAL-1",
        "--our-price",
        "48000.00",
    )
    assert (
        cli(
            "bid-desk",
            "review-add",
            "--code",
            "REV-9",
            "--opportunity",
            "OPP-9",
            "--outcome",
            "won",
            "--reviewed-on",
            "2027-05-10",
            "--reason",
            "quality",
            "--our-price",
            "48000.00",
            "--quality-score-bps",
            "9000",
            "--price-score-bps",
            "7000",
        )
        == 0
    )


def test_negative_answers_exit_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    db = Database(cli.path)
    db.migrate()
    lost_review(db)
    db.close()
    assert cli("bid-desk", "block-expiring", "--as-of", "2027-11-15") == 1
    assert "BLK-QUAL" in capsys.readouterr().out
    assert cli("bid-desk", "overview", "--as-of", "2027-12-05") == 1
    assert "ready=False" in capsys.readouterr().out
    assert cli("bid-desk", "report-deadlines", "--as-of", "2027-03-20") == 0
    cli.ok("bid-desk", "report-pipeline", "--group-by", "band")
    assert "group=medium" in capsys.readouterr().out
    cli.ok("bid-desk", "report-win-rate")
    assert "win_rate_bps=0" in capsys.readouterr().out
    cli.ok("bid-desk", "reason-analysis", "--outcome", "lost")
    assert "average_price_gap_bps=1500" in capsys.readouterr().out
    # Unusable input is exit 2, not a traceback.
    assert (
        cli(
            "bid-desk",
            "opp-add",
            "--code",
            "OPP-BAD",
            "--title",
            "Bad",
            "--buyer",
            "BUYER",
            "--sector",
            "retail",
            "--estimated-value",
            "100.00",
            "--contract-months",
            "12",
            "--deadline-on",
            "2027-05-01",
            "--discovered-on",
            "2027-01-05",
            "--owner",
            "BID-TEAM",
            "--win-probability-bps",
            "3000",
        )
        == 2
    )
    assert cli("bid-desk", "block-show", "NOPE") == 2
    assert (
        cli(
            "bid-desk",
            "usage-record",
            "--version",
            "BLK-QUAL-V1",
            "--opportunity",
            "OPP-1",
            "--section",
            "Late",
            "--on",
            "2027-12-01",
        )
        == 2
    )
