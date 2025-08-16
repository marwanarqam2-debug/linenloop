"""Construction CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from conftest import Cli
from construction_seed import construction_world, welfare_unit
from linenloop.db import Database


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    construction_world(db)
    db.close()


def test_site_and_workwear_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok("construction", "site-list", "--status", "active")
    cli.ok("construction", "crew-list", "--site", "SITE-1")
    cli.ok("construction", "worker-list", "--crew", "CRW-EL")
    cli.ok(
        "construction",
        "garment-issue",
        "--code",
        "ISS-1",
        "--worker",
        "W-001",
        "--item",
        "OVR-1",
        "--quantity",
        "5",
        "--issued-on",
        "2027-02-01",
        "--soil-class",
        "heavy",
    )
    capsys.readouterr()
    # Past the exchange due date the answer is negative: exit 1.
    assert cli("construction", "exchange-due", "--as-of", "2027-02-10") == 1
    out = capsys.readouterr().out
    assert "code=ISS-1" in out
    assert "days_overdue=2" in out
    cli.ok(
        "construction",
        "garment-return",
        "ISS-1",
        "--returned-on",
        "2027-02-10",
        "--returned-quantity",
        "4",
        "--lost-quantity",
        "1",
    )
    out = capsys.readouterr().out
    assert "charge_cents=61.20" in out
    assert cli("construction", "exchange-due", "--as-of", "2027-02-10") == 0
    # Contaminated soil for a standard-profile worker is unusable: exit 2.
    assert (
        cli(
            "construction",
            "garment-issue",
            "--code",
            "ISS-2",
            "--worker",
            "W-002",
            "--item",
            "OVR-1",
            "--quantity",
            "1",
            "--issued-on",
            "2027-02-01",
            "--soil-class",
            "contaminated",
        )
        == 2
    )


def test_ppe_compliance_exit(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert cli("construction", "ppe-compliance", "--as-of", "2027-02-01") == 1
    for code, worker, kind in (
        ("PPE-1", "W-001", "respirator"),
        ("PPE-2", "W-002", "helmet"),
        ("PPE-3", "W-003", "hi_vis"),
    ):
        cli.ok(
            "construction",
            "ppe-check",
            "--code",
            code,
            "--worker",
            worker,
            "--ppe-kind",
            kind,
            "--checked-on",
            "2027-01-15",
            "--expires-on",
            "2027-07-15",
        )
    capsys.readouterr()
    assert cli("construction", "ppe-compliance", "--as-of", "2027-02-01") == 0
    out = capsys.readouterr().out
    assert "compliant=3" in out


def test_hire_and_subcontractor_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "construction",
        "hire-item-add",
        "--code",
        "MIX-1",
        "--name",
        "Mixer",
        "--category",
        "plant",
        "--daily-rate-cents",
        "2500",
        "--deposit-cents",
        "10000",
        "--plant",
        "NORTH",
    )
    cli.ok(
        "construction",
        "hire-contract-add",
        "--code",
        "HIRE-1",
        "--site",
        "SITE-1",
        "--hire-item",
        "MIX-1",
        "--starts-on",
        "2027-02-01",
        "--due-on",
        "2027-02-05",
    )
    cli.ok(
        "construction",
        "hire-inspect",
        "--code",
        "INS-1",
        "--contract",
        "HIRE-1",
        "--kind",
        "checkout",
        "--condition",
        "good",
        "--inspected-on",
        "2027-02-01",
        "--inspector",
        "ivy",
    )
    cli.ok(
        "construction",
        "hire-inspect",
        "--code",
        "INS-2",
        "--contract",
        "HIRE-1",
        "--kind",
        "offhire",
        "--condition",
        "damaged",
        "--inspected-on",
        "2027-02-04",
        "--inspector",
        "ivy",
        "--damage-cents",
        "3000",
    )
    # The creator cannot settle their own hire: exit 2.
    assert cli("construction", "hire-settle", "HIRE-1", "--on", "2027-02-05") == 2
    capsys.readouterr()
    assert cli("construction", "hire-settle", "HIRE-1", "--on", "2027-02-05", actor="pat") == 0
    out = capsys.readouterr().out
    assert "balance_due_cents=30.00" in out
    cli.ok(
        "construction",
        "hire-report",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
    )
    cli.ok(
        "construction",
        "sub-add",
        "--code",
        "SUB-1",
        "--name",
        "Overflow Wash",
        "--capacity-pieces-per-day",
        "1000",
        "--rate-cents-per-piece",
        "120",
        "--retention-bps",
        "500",
    )
    cli.ok("construction", "sub-list")
    cli.ok(
        "construction",
        "batch-send",
        "--code",
        "BAT-1",
        "--subcontractor",
        "SUB-1",
        "--site",
        "SITE-1",
        "--pieces",
        "1000",
        "--sent-on",
        "2027-02-01",
        "--due-on",
        "2027-02-03",
    )
    cli.ok(
        "construction",
        "batch-return",
        "BAT-1",
        "--returned-on",
        "2027-02-03",
        "--returned-pieces",
        "980",
        "--rejected-pieces",
        "30",
    )
    cli.ok(
        "construction",
        "batch-check",
        "--code",
        "CHK-1",
        "--batch",
        "BAT-1",
        "--sample-pieces",
        "200",
        "--defects",
        "16",
        "--checked-on",
        "2027-02-04",
        "--checker",
        "kim",
    )
    capsys.readouterr()
    assert cli("construction", "batch-settle", "BAT-1", "--on", "2027-02-05", actor="pat") == 0
    out = capsys.readouterr().out
    assert "net_cents=1050.51" in out
    cli.ok("construction", "batch-list", "--status", "settled")


def test_welfare_charge_and_overview_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    db = Database(cli.path)
    welfare_unit(db)
    db.close()
    capsys.readouterr()
    assert cli("construction", "welfare-overdue", "--as-of", "2027-01-10") == 1
    cli.ok(
        "construction",
        "welfare-service",
        "--code",
        "SVC-1",
        "--unit",
        "WEL-1",
        "--serviced-on",
        "2027-01-10",
        "--towels-exchanged",
        "38",
    )
    cli.ok("construction", "welfare-list", "--site", "SITE-1")
    cli.ok(
        "construction",
        "charge-add",
        "--code",
        "CHG-1",
        "--site",
        "SITE-1",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--total-cents",
        "100",
    )
    capsys.readouterr()
    assert (
        cli(
            "construction",
            "charge-allocate",
            "CHG-1",
            "--on",
            "2027-03-01",
            actor="pat",
        )
        == 0
    )
    out = capsys.readouterr().out
    assert "amount_cents=0.47" in out
    # Workers have no PPE checks, so the overview is not ready: exit 1.
    assert cli("construction", "overview", "--as-of", "2027-01-10") == 1


def test_site_add_via_cli_and_json(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    cli.ok(
        "construction",
        "site-add",
        "--code",
        "SITE-2",
        "--customer",
        "BLD-01",
        "--name",
        "Depot",
        "--starts-on",
        "2027-03-01",
        "--plant",
        "NORTH",
        "--phase",
        "fitout",
        "--soil-class",
        "heavy",
        "--exchange-cadence-days",
        "3",
    )
    cli.ok("construction", "site-activate", "SITE-2")
    capsys.readouterr()
    assert cli("--json", "construction", "site-show", "SITE-2") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "SITE-2"
    assert payload["status"] == "active"
    assert payload["exchange_cadence_days"] == 3
    assert cli("--json", "construction", "overview", "--as-of", "2027-03-02") == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is False
    assert payload["active_sites"] == 2
