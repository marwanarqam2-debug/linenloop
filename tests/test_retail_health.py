"""Retail health checks, export spec, migration and audit trail."""

from __future__ import annotations

from conftest import table_names
from linenloop import export_spec_retail, health_retail, retail_tills
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_retail import RETAIL_MIGRATIONS
from retail_seed import ACTOR, paid_order


def checks_by_name(db: Database) -> dict[str, dict]:
    return {check["name"]: check for check in health_retail.retail_checks(db, table_names(db))}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in RETAIL_MIGRATIONS] == [56]
    assert RETAIL_MIGRATIONS[0][1].count("CREATE TABLE") == 14


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = table_names(db)
    for table, columns in export_spec_retail.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_retail.TABLES) == 14


def test_health_checks_pass_on_clean_retail(db: Database) -> None:
    paid_order(db)
    checks = checks_by_name(db)
    assert len(checks) == 15
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["retail_till_reconciliation"]["status"] == "ok"
    assert checks["retail_loyalty_ledger_mirror"]["status"] == "ok"
    assert checks["retail_credit_ledger_mirror"]["status"] == "ok"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "retail_order_totals" in names


def test_health_fails_on_ledger_corruption(db: Database) -> None:
    paid_order(db)
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE retail_members SET points_balance = 1 WHERE code = 'MIA'")
        db.execute("UPDATE retail_subscriptions SET credits_balance = 99 WHERE code = 'SUB-1'")
    checks = checks_by_name(db)
    assert checks["retail_loyalty_ledger_mirror"]["status"] == "fail"
    assert checks["retail_credit_ledger_mirror"]["status"] == "fail"


def test_health_fails_on_till_corruption(db: Database) -> None:
    paid_order(db)
    retail_tills.close_till(db, ACTOR, "TILL-1", 8_288, "2027-01-05")
    with db.write():
        db.execute("UPDATE retail_till_sessions SET expected_cash_cents = 1 WHERE code = 'TILL-1'")
    checks = checks_by_name(db)
    assert checks["retail_till_reconciliation"]["status"] == "fail"


def test_audit_trail_names_actor(db: Database) -> None:
    paid_order(db)
    rows = db.query("SELECT actor, action FROM audit_log WHERE entity LIKE 'retail%' ORDER BY id")
    actions = {str(row["action"]) for row in rows}
    assert "retail_store.create" in actions
    assert "retail_order.pay" in actions
    assert "retail_credit.use" in actions
    assert "retail_loyalty.earn" in actions
    assert all(row["actor"] == ACTOR for row in rows)
