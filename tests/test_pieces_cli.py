"""Piece, scan and trace CLI through the real entry point."""

from __future__ import annotations

import json

import pytest

from conftest import Cli


@pytest.fixture()
def seeded(cli: Cli) -> Cli:
    cli.add_customer()
    cli.add_item(weight_grams=650)
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.ok("site", "add", "--customer", "HTL-01", "--code", "north", "--name", "North Wing")
    cli.ok(
        "piece",
        "register-range",
        "--item",
        "SHT-Q",
        "--prefix",
        "SHT",
        "--first-serial",
        "1",
        "--count",
        "4",
        "--plant",
        "NORTH",
    )
    return cli


def test_piece_cli_flow(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok("piece", "show", "SHT-000001")
    assert "status=plant_clean" in capsys.readouterr().out
    seeded.ok(
        "piece",
        "move",
        "SHT-000001",
        "--event",
        "deliver",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--at",
        "2027-01-02T10:00",
    )
    seeded.ok("piece", "history", "SHT-000001")
    out = capsys.readouterr().out
    assert "event_kind=commission" in out and "event_kind=deliver" in out
    seeded.ok("piece", "counts")
    seeded.ok("piece", "coverage")
    seeded.ok("piece", "position", "--customer", "HTL-01")
    assert seeded("piece", "move", "SHT-000001", "--event", "deliver", "--customer", "HTL-01") == 2


def test_scan_import_exit_codes(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    status = seeded(
        "scan",
        "import",
        "--code",
        "SC-1",
        "--event",
        "deliver",
        "--tags",
        "SHT-000002,SHT-000003,GHOST-1",
        "--customer",
        "HTL-01",
        "--site",
        "north",
        "--at",
        "2027-01-02T10:00",
    )
    assert status == 1  # partial: one unknown tag
    out = capsys.readouterr().out
    assert "accepted=2" in out and "unknown_tag" in out
    seeded.ok("scan", "show", "SC-1")
    seeded.ok("scan", "lines", "SC-1", "--outcome", "unknown_tag")
    assert "GHOST-1" in capsys.readouterr().out
    assert (
        seeded(
            "scan", "reconcile", "--expected", "SHT-000001,SHT-000002", "--scanned", "SHT-000001"
        )
        == 1
    )
    seeded.ok("scan", "reconcile", "--expected", "SHT-000001", "--scanned", "SHT-000001")


def test_trace_and_life_cli(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok(
        "wash",
        "create",
        "--code",
        "WB-1",
        "--program",
        "standard",
        "--capacity-grams",
        "100000",
        "--plant",
        "NORTH",
    )
    seeded.ok(
        "scan",
        "import",
        "--code",
        "SC-W",
        "--event",
        "wash_start",
        "--tags",
        "SHT-000001,SHT-000002",
        "--batch",
        "WB-1",
        "--at",
        "2027-01-02T07:00",
    )
    seeded.ok("trace", "batch", "WB-1")
    assert "SHT-000001" in capsys.readouterr().out
    seeded.ok("trace", "co-washed", "SHT-000001")
    seeded.ok("trace", "forward", "WB-1")
    seeded.ok("piece", "life-rule", "--item", "SHT-Q", "--max-washes", "100", "--warn-washes", "80")
    seeded.ok("piece", "life-rules")
    seeded.ok("piece", "due", "--as-of", "2027-02-01")
    seeded.ok("piece", "forecast", "--as-of", "2027-02-01")
    seeded.ok("piece", "age-profile", "--as-of", "2027-02-01")
    seeded.ok("piece", "recovery")


def test_piece_json_output(seeded: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seeded.ok("--json", "piece", "list", "--status", "plant_clean")
    rows = json.loads(capsys.readouterr().out)
    assert len(rows) == 4
    assert rows[0]["tag"] == "SHT-000001"
