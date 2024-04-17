"""Finance-II health checks, export spec, migration and audit trail."""

from __future__ import annotations

from pathlib import Path

import pytest

from finance2_seed import ACTOR, bank_account, currency_with_rate, gateway, issued_invoice
from linenloop import export_spec_finance2, gateways, health_finance2, invoice_fx, treasury
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_finance2 import FINANCE2_MIGRATIONS


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_finance2.finance2_checks(db, tables)}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in FINANCE2_MIGRATIONS] == [44]
    script = FINANCE2_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 18


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_finance2.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_finance2.TABLES) == 18


def test_health_checks_pass_on_clean_finance2(db: Database) -> None:
    bank_account(db, opening_cents=100000, minimum_cents=1000)
    issued_invoice(db)
    currency_with_rate(db)
    invoice_fx.assign_invoice_currency(db, ACTOR, "INV-1", "EUR", "2027-02-01")
    checks = checks_by_name(db)
    assert len(checks) == 16
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["invoice_fx_identity"]["status"] == "ok"
    assert checks["bank_transfer_pairs"]["status"] == "ok"


def test_health_warns_on_below_minimum_and_open_exceptions(db: Database, tmp_path: Path) -> None:
    bank_account(db, opening_cents=100, minimum_cents=100000)
    gateway(db)
    path = tmp_path / "set.csv"
    path.write_text(
        "settlement_ref,payment_ref,invoice_code,gross,fee,net,currency,settled_on\n"
        "S-1,ghost,,1.00,0.00,1.00,USD,2027-02-12\n",
        encoding="utf-8",
    )
    gateways.import_settlement_file(db, ACTOR, "SET-1", "GW-1", path.name, "csv", str(tmp_path))
    from linenloop import settlement_match

    settlement_match.match_settlement_batch(db, ACTOR, "SET-1")
    checks = checks_by_name(db)
    assert checks["bank_accounts_below_minimum"]["status"] == "warn"
    assert checks["settlement_exceptions_open"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "settlement_exceptions_open" in names


def test_health_fails_on_corrupted_invariants(db: Database) -> None:
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    bank_account(db, opening_cents=100000)
    db.execute("UPDATE bank_accounts SET account_tail = '12345678' WHERE code = 'OPS'")
    checks = checks_by_name(db)
    assert checks["bank_account_tails"]["status"] == "fail"


def test_mutations_are_audited_with_actor(db: Database) -> None:
    bank_account(db)
    treasury.record_movement(db, ACTOR, "OPS", "receipt", 100, "2027-01-10", "x")
    currency_with_rate(db)
    rows = db.query(
        "SELECT actor, action FROM audit_log WHERE action LIKE 'bank%'"
        " OR action LIKE 'currency%' OR action LIKE 'fx%' ORDER BY id"
    )
    assert [(row["actor"], row["action"]) for row in rows] == [
        (ACTOR, "bank_account.add"),
        (ACTOR, "bank_movement.record"),
        (ACTOR, "currency.add"),
        (ACTOR, "fx_rate.add"),
    ]
    with pytest.raises(Exception, match="actor is required"):
        treasury.record_movement(db, "", "OPS", "receipt", 100, "2027-01-10", "x")
