"""Clinic CLI: exit codes 0 (answered), 1 (negative), 2 (unusable)."""

from __future__ import annotations

import json

import pytest

from clinic_seed import SECOND, THIRD, clinic_world
from conftest import Cli, table_names
from linenloop.db import Database
from linenloop.export_spec import TABLES
from linenloop.health_clinic import clinic_checks


def seed(cli: Cli) -> None:
    db = Database(cli.path)
    db.migrate()
    clinic_world(db)
    db.close()


def test_site_programme_exchange_flow(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    cli.ok(
        "clinic",
        "site-add",
        "--code",
        "VET-1",
        "--name",
        "Paws Vet",
        "--kind",
        "vet",
        "--customer",
        "CUST-VET",
        "--chairs",
        "2",
    )
    assert "site_kind=vet" in capsys.readouterr().out
    cli.ok(
        "clinic",
        "unit-add",
        "--code",
        "SURG-9",
        "--site",
        "VET-1",
        "--kind",
        "surgery",
        "--ref",
        "SYN-901",
        "--capacity",
        "60",
    )
    capsys.readouterr()
    cli.ok(
        "clinic",
        "programme-add",
        "--code",
        "PROG-VET",
        "--site",
        "VET-1",
        "--kind",
        "surgery_linen",
        "--name",
        "Surgery linen",
        "--starts-on",
        "2027-02-01",
        "--per-piece",
        "0.95",
        "--exchange-fee",
        "4.00",
        "--decon-fee",
        "2.50",
    )
    out = capsys.readouterr().out
    assert "per_piece_cents=0.95" in out
    cli.ok(
        "clinic",
        "par-set",
        "--programme",
        "PROG-VET",
        "--unit",
        "SURG-9",
        "--item",
        "drape",
        "--par",
        "20",
        "--min",
        "5",
    )
    capsys.readouterr()
    cli.ok("clinic", "programme-status", "PROG-VET", "--status", "active")
    capsys.readouterr()
    assert (
        cli(
            "--json",
            "clinic",
            "exchange-record",
            "--code",
            "EX-V1",
            "--programme",
            "PROG-VET",
            "--unit",
            "SURG-9",
            "--kind",
            "delivery",
            "--occurred-at",
            "2027-02-02T08:00",
            "--lines",
            "drape=15:0:0",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["delivered_qty"] == 15 and payload["quarantine_code"] == ""
    cli.ok("clinic", "outstanding", "--programme", "PROG-VET")
    assert "outstanding_qty=15" in capsys.readouterr().out
    # Unusable input is exit 2, not a traceback.
    assert (
        cli(
            "clinic",
            "exchange-record",
            "--code",
            "EX-V2",
            "--programme",
            "NOPE",
            "--unit",
            "SURG-9",
            "--kind",
            "delivery",
            "--occurred-at",
            "2027-02-02T08:00",
            "--lines",
            "drape=1:0:0",
        )
        == 2
    )
    capsys.readouterr()


def test_charge_flow_and_second_person_exit_two(
    cli: Cli, capsys: pytest.CaptureFixture[str]
) -> None:
    seed(cli)
    capsys.readouterr()
    cli.ok(
        "clinic",
        "charge-run",
        "--code",
        "CHG-1",
        "--site",
        "DENT-1",
        "--period-start",
        "2027-02-01",
        "--period-end",
        "2027-02-28",
        "--surcharge-bps",
        "1000",
        "--tax-bps",
        "2000",
    )
    assert "total_cents=88.44" in capsys.readouterr().out
    # The creator cannot approve their own run.
    assert cli("clinic", "charge-approve", "CHG-1", "--on", "2027-03-01") == 2
    capsys.readouterr()
    cli.ok("clinic", "charge-approve", "CHG-1", "--on", "2027-03-01", actor=SECOND)
    capsys.readouterr()
    cli.ok(
        "clinic",
        "charge-settle",
        "CHG-1",
        "--on",
        "2027-03-05",
        "--settlement-ref",
        "PAY-1",
        actor=THIRD,
    )
    assert "status=settled" in capsys.readouterr().out
    cli.ok("clinic", "charge-show", "CHG-1")
    assert "PROG-CHAIR" in capsys.readouterr().out


def test_compliance_and_overview_exit_one(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    assert (
        cli(
            "clinic",
            "compliance-evaluate",
            "--code",
            "CHK-1",
            "--site",
            "DENT-1",
            "--checked-at",
            "2027-02-10T09:00",
        )
        == 1
    )
    assert "verdict=fail" in capsys.readouterr().out
    assert cli("clinic", "overview", "--as-of", "2027-02-10") == 1
    assert "ready=False" in capsys.readouterr().out
    cli.ok("clinic", "quarantine-list", "--status", "quarantined")
    out = capsys.readouterr().out
    assert "EX-2-Q" in out and "EX-A2-Q" in out
    cli.ok("clinic", "compliance-show", "CHK-1")
    assert "decon_overdue" in capsys.readouterr().out


def test_health_and_export_spec(cli: Cli, capsys: pytest.CaptureFixture[str]) -> None:
    seed(cli)
    capsys.readouterr()
    db = Database(cli.path)
    checks = clinic_checks(db, table_names(db))
    assert checks
    assert all(check["status"] in ("ok", "warn") for check in checks), checks
    # Corrupt the ledger by hand: doctor must fail the exchange check.
    db.execute("UPDATE clinic_exchanges SET variance_qty = variance_qty + 1 WHERE code = 'EX-1'")
    checks = clinic_checks(db, table_names(db))
    failed = [check for check in checks if check["status"] == "fail"]
    assert [check["name"] for check in failed] == ["clinic_exchange_ledger"]
    # Export spec covers every clinic table, columns matching schema.
    clinic_tables = {name for name in table_names(db) if name.startswith("clinic_")}
    assert clinic_tables <= set(TABLES)
    for table in sorted(clinic_tables):
        pragma = db.query(f"PRAGMA table_info({table})")
        assert tuple(row["name"] for row in pragma) == TABLES[table], table
    db.close()
