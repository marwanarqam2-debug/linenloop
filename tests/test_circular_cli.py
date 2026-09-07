"""Circular CLI: text, JSON and the 0/1/2 exit contract."""

from __future__ import annotations

import json

import pytest

from circular_seed import SECOND, circular_world
from conftest import Cli
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    circular_world(db)
    db.close()


def test_seeded_world_text_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("circular", "partner-show", "REC-1")
    out = capsys.readouterr().out
    assert "status=active" in out and "utilisation_bps=2750" in out
    assert cli("--json", "circular", "lot-show", "LOT-1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "closed"
    assert payload["composition_bps"] == 10000
    cli.ok("circular", "sorting-show", "SORT-1")
    assert "diversion_bps=9000" in capsys.readouterr().out
    cli.ok("circular", "custody-list", "--shipment", "SHP-REC")
    assert "CARRIER-1" in capsys.readouterr().out
    assert cli("circular", "lot-show", "NOPE") == 2


def test_reports_and_negative_answers(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "circular",
        "report-diversion",
        "--period-start-on",
        "2027-02-01",
        "--period-end-on",
        "2027-02-28",
    )
    assert "diversion_bps=9000" in capsys.readouterr().out
    # A stricter target is the negative answer: exit 1.
    assert (
        cli(
            "circular",
            "report-diversion",
            "--period-start-on",
            "2027-02-01",
            "--period-end-on",
            "2027-02-28",
            "--target-bps",
            "9500",
        )
        == 1
    )
    capsys.readouterr()
    cli.ok(
        "circular",
        "report-circularity",
        "--period-start-on",
        "2027-01-01",
        "--period-end-on",
        "2027-06-30",
    )
    assert "circularity_bps=4000" in capsys.readouterr().out
    cli.ok("circular", "report-epr", "--as-of", "2027-05-01")
    assert "outstanding_cents=0" in capsys.readouterr().out
    cli.ok(
        "circular",
        "scorecard",
        "--partner",
        "REC-1",
        "--period-start-on",
        "2027-02-01",
        "--period-end-on",
        "2027-03-31",
    )
    assert "score_bps=9189" in capsys.readouterr().out
    cli.ok("circular", "overview", "--as-of", "2027-04-20")
    assert "ready=True" in capsys.readouterr().out


def test_full_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "circular",
        "partner-add",
        "--code",
        "REC-1",
        "--name",
        "ReFibre",
        "--process-kind",
        "mechanical_recycling",
        "--country-code",
        "GB",
        "--capacity-grams",
        "2000000",
        "--capacity-start-on",
        "2027-01-01",
        "--capacity-end-on",
        "2027-12-31",
        "--certification-ref",
        "CERT-1",
        "--certified-until-on",
        "2028-06-30",
    )
    for fibre_kind, cap in (("cotton", "10000"), ("polyester", "10000"), ("elastane", "500")):
        cli.ok(
            "circular",
            "partner-fibre-add",
            "--partner",
            "REC-1",
            "--fibre-kind",
            fibre_kind,
            "--max-share-bps",
            cap,
        )
    cli.ok("circular", "partner-status", "REC-1", "--status", "active", "--on", "2027-01-05")
    cli.ok(
        "circular",
        "lot-add",
        "--code",
        "LOT-1",
        "--source",
        "end_of_contract",
        "--origin-code",
        "PLANT-1",
        "--received-on",
        "2027-02-01",
        "--total-grams",
        "1000000",
        "--item-count",
        "4000",
    )
    for fibre_kind, share in (("cotton", "6000"), ("polyester", "3500"), ("elastane", "500")):
        cli.ok(
            "circular",
            "lot-fibre-add",
            "--lot",
            "LOT-1",
            "--fibre-kind",
            fibre_kind,
            "--share-bps",
            share,
        )
    # The booker cannot seal; exit 2, then jo can.
    assert cli("circular", "lot-seal", "LOT-1", "--on", "2027-02-03") == 2
    cli.ok("circular", "lot-seal", "LOT-1", "--on", "2027-02-03", actor=SECOND)
    cli.ok(
        "circular",
        "sorting-add",
        "--code",
        "SORT-1",
        "--lot",
        "LOT-1",
        "--sorted-on",
        "2027-02-05",
        "--operator-code",
        "SORT-TEAM",
    )
    for outcome_kind, grams in (
        ("reuse", "200000"),
        ("recycle", "550000"),
        ("downcycle", "150000"),
        ("landfill", "100000"),
    ):
        cli.ok(
            "circular",
            "sorting-outcome-add",
            "--run",
            "SORT-1",
            "--outcome-kind",
            outcome_kind,
            "--grams",
            grams,
        )
    cli.ok("circular", "sorting-complete", "SORT-1", "--on", "2027-02-06")
    cli.ok(
        "circular",
        "shipment-add",
        "--code",
        "SHP-REC",
        "--lot",
        "LOT-1",
        "--partner",
        "REC-1",
        "--stream-kind",
        "recycle",
        "--grams",
        "550000",
        "--planned-on",
        "2027-02-10",
        "--due-on",
        "2027-02-20",
        "--transport-cost",
        "125.00",
    )
    cli.ok(
        "circular",
        "custody-add",
        "--shipment",
        "SHP-REC",
        "--from-party",
        "PLANT-1",
        "--to-party",
        "CARRIER-1",
        "--handed-on",
        "2027-02-10",
        "--grams",
        "550000",
        "--seal-ref",
        "SEAL-1",
    )
    cli.ok(
        "circular",
        "shipment-dispatch",
        "SHP-REC",
        "--on",
        "2027-02-10",
        "--vehicle-ref",
        "VEH-1",
    )
    cli.ok(
        "circular",
        "custody-add",
        "--shipment",
        "SHP-REC",
        "--from-party",
        "CARRIER-1",
        "--to-party",
        "REC-1",
        "--handed-on",
        "2027-02-12",
        "--grams",
        "548000",
        "--seal-ref",
        "SEAL-2",
    )
    cli.ok(
        "circular",
        "shipment-receive",
        "SHP-REC",
        "--on",
        "2027-02-12",
        "--received-grams",
        "548000",
        actor=SECOND,
    )
    capsys.readouterr()
    cli.ok("circular", "shipment-show", "SHP-REC")
    assert "discrepancy_grams=2000" in capsys.readouterr().out


def test_epr_and_claim_flow_via_cli(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("circular", "epr-show", "EPR-GB-1")
    out = capsys.readouterr().out
    assert "fee_cents=765.00" in out  # money renders as decimal
    cli.ok("circular", "claim-show", "CLM-1")
    assert "content_bps=3750" in capsys.readouterr().out
    cli.ok("circular", "output-show", "OUT-1")
    assert "yield_bps=8000" in capsys.readouterr().out
    # A fresh obligation through the CLI: rate is decimal per kg.
    cli.ok(
        "circular",
        "epr-add",
        "--code",
        "EPR-DE-1",
        "--market-code",
        "DE",
        "--category-name",
        "towels",
        "--period-start-on",
        "2027-01-01",
        "--period-end-on",
        "2027-03-31",
        "--rate-per-kg",
        "0.50",
    )
    cli.ok(
        "circular",
        "epr-placement-add",
        "--obligation",
        "EPR-DE-1",
        "--placed-on",
        "2027-02-01",
        "--grams",
        "100000",
        "--reference",
        "REF-1",
    )
    cli.ok("circular", "epr-accrue", "EPR-DE-1", "--on", "2027-04-05")
    assert (
        cli(
            "circular",
            "epr-settle",
            "EPR-DE-1",
            "--on",
            "2027-04-10",
            "--paid",
            "50.00",
            "--settlement-ref",
            "PAY-9",
        )
        == 2
    )  # accruer cannot settle
    cli.ok(
        "circular",
        "epr-settle",
        "EPR-DE-1",
        "--on",
        "2027-04-10",
        "--paid",
        "50.00",
        "--settlement-ref",
        "PAY-9",
        actor=SECOND,
    )
    capsys.readouterr()
