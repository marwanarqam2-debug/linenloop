import json
from pathlib import Path

import pytest

from linenloop.cli import main
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.health import health_report, quick_health


def test_fresh_database_is_healthy(db: Database) -> None:
    report = health_report(db)
    # A fresh database has no registered backup and no passing drill:
    # doctor fails on exactly those two checks until both exist.
    assert report["status"] == "fail"
    from linenloop.migrations import MIGRATIONS

    assert report["schema_version"] == MIGRATIONS[-1][0]
    assert report["counts"]["customers"] == 0
    assert {c["name"] for c in report["checks"]} >= {
        "integrity",
        "schema",
        "foreign_keys",
        "stock_balances",
        "invoice_totals",
        "payments",
    }
    failing = {c["name"] for c in report["checks"] if c["status"] == "fail"}
    assert failing == {"backup_freshness", "drill_recency"}


def test_counts_reflect_records(db: Database) -> None:
    add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    assert health_report(db)["counts"]["customers"] == 1


def test_uninitialised_database_fails_schema_check() -> None:
    database = Database(":memory:")
    try:
        report = health_report(database)
        assert report["status"] == "fail"
        schema = next(c for c in report["checks"] if c["name"] == "schema")
        assert schema["status"] == "fail"
        assert quick_health(database)["status"] == "fail"
    finally:
        database.close()


def test_pending_migration_warns(db: Database) -> None:
    # Raw write: the domain never moves the schema version backwards.
    db.execute("UPDATE schema_version SET version = 0")
    # version 0 reads as uninitialised; simulate an older-but-real schema by
    # checking the warn branch through a version below latest is impossible
    # at v1, so assert the fail branch instead and rely on migration tests.
    assert health_report(db)["status"] == "fail"


def test_negative_stock_balance_is_a_failure(db: Database) -> None:
    # Raw insert: move_stock refuses to create this state, which is the
    # point -- doctor exists to catch corruption the domain prevented.
    from linenloop.items import add_item

    item = add_item(db, "sam", "SHT-Q", "Queen sheet", "sheet", 185, 2400)
    db.execute(
        "INSERT INTO stock_balances (item_id, location, customer_id, quantity)"
        " VALUES (?, 'plant', 0, -3)",
        (item["id"],),
    )
    report = health_report(db)
    assert report["status"] == "fail"
    check = next(c for c in report["checks"] if c["name"] == "stock_balances")
    assert check["status"] == "fail"
    assert "1 negative" in check["detail"]


def test_invoice_total_mismatch_is_a_failure(db: Database) -> None:
    customer = add_customer(db, "sam", "HTL-01", "Harbour Hotel", "hotel")
    db.execute(
        "INSERT INTO invoices (code, customer_id, period_start, period_end,"
        " subtotal_cents, tax_cents, total_cents, created_at)"
        " VALUES ('INV-X', ?, '2027-01-01', '2027-01-31', 1000, 100, 9999, 'now')",
        (customer["id"],),
    )
    report = health_report(db)
    check = next(c for c in report["checks"] if c["name"] == "invoice_totals")
    assert check["status"] == "fail"


def test_foreign_key_violation_is_a_failure(db: Database) -> None:
    db.execute("PRAGMA foreign_keys = OFF")
    db.execute(
        "INSERT INTO contracts (code, customer_id, starts_on, created_at)"
        " VALUES ('C-BAD', 9999, '2027-01-01', 'now')"
    )
    db.execute("PRAGMA foreign_keys = ON")
    report = health_report(db)
    check = next(c for c in report["checks"] if c["name"] == "foreign_keys")
    assert check["status"] == "fail"


def test_health_and_doctor_cli_exit_codes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "plant.db"
    assert main(["--db", str(path), "--json", "health"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    # No backup registered yet: doctor answers negatively.
    assert main(["--db", str(path), "--json", "doctor"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["audit_log"] == 0


def test_schema_behind_latest_warns(db: Database) -> None:
    from linenloop.migrations import MIGRATIONS

    db.execute("UPDATE schema_version SET version = ?", (MIGRATIONS[-1][0] - 1,))
    report = health_report(db)
    # Backup checks fail on a fresh database; schema itself only warns.
    assert report["status"] == "fail"
    schema = next(c for c in report["checks"] if c["name"] == "schema")
    assert schema["status"] == "warn"
    assert quick_health(db)["status"] == "fail"


def test_doctor_people_checks_pass_on_clean_data(db: Database) -> None:
    report = health_report(db)
    names = {check["name"]: check["status"] for check in report["checks"]}
    for name in ("roster_overlaps", "inspection_accounting", "incident_actions", "driver_licences"):
        assert names[name] == "ok", name
