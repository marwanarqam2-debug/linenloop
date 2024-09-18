"""ESG health checks, export spec, migration and audit trail."""

from __future__ import annotations

import pytest

from esg_seed import ACTOR, customers_with_deliveries, january_plant, january_report
from linenloop import esg_evidence, esg_statements, export_spec_esg, health_esg
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_esg import ESG_MIGRATIONS


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_esg.esg_checks(db, tables)}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in ESG_MIGRATIONS] == [48]
    script = ESG_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 14


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_esg.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_esg.TABLES) == 14


def test_health_checks_pass_on_clean_esg(db: Database) -> None:
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    esg_evidence.seal_pack(db, ACTOR, "PACK-1", "2027-02-10")
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    checks = checks_by_name(db)
    assert len(checks) == 13
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["esg_report_line_totals"]["status"] == "ok"
    assert checks["esg_statement_reconciliation"]["status"] == "ok"
    # The draft report awaiting finalisation is a warning, not a failure.
    assert checks["esg_reports_draft"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "esg_statement_reconciliation" in names


def test_health_warns_on_gaps_and_fails_on_corruption(db: Database) -> None:
    january_plant(db, water_factor=False)
    january_report(db)
    checks = checks_by_name(db)
    assert checks["esg_reports_incomplete"]["status"] == "warn"
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE esg_reports SET total_grams_milli = 1 WHERE code = 'RPT-2027-01'")
    checks = checks_by_name(db)
    assert checks["esg_report_line_totals"]["status"] == "fail"
    assert checks["esg_report_scope_totals"]["status"] == "fail"


def test_mutations_are_audited_with_actor(db: Database) -> None:
    january_plant(db)
    january_report(db)
    esg_evidence.create_pack(db, ACTOR, "PACK-1", "RPT-2027-01")
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'esg%' ORDER BY id")
    actions = [(row["actor"], row["action"]) for row in rows]
    assert (ACTOR, "esg_scope_mapping.create") in actions
    assert (ACTOR, "esg_definition.create") in actions
    assert (ACTOR, "esg_report.create") in actions
    assert (ACTOR, "esg_evidence_pack.create") in actions
    with pytest.raises(Exception, match="actor is required"):
        esg_evidence.create_pack(db, "", "PACK-2", "RPT-2027-01")


def test_health_fails_on_statement_and_signoff_corruption(db: Database) -> None:
    january_plant(db)
    january_report(db)
    customers_with_deliveries(db)
    esg_statements.run_statements(db, ACTOR, "STMT-1", "RPT-2027-01", "delivered_weight")
    # Raw writes: the domain allocates exactly and segregates
    # sign-off; these states exist only if something bypassed it.
    with db.write():
        db.execute(
            "UPDATE esg_customer_statements SET allocated_grams_milli = 1 "
            "WHERE code = 'STMT-1-HTL-01'"
        )
    checks = checks_by_name(db)
    assert checks["esg_statement_reconciliation"]["status"] == "fail"
    from linenloop import esg_disclosure

    esg_disclosure.add_disclosure_item(db, ACTOR, "DISC-1", "ESG-2027", "GRI 305-1", "Scope 1")
    esg_disclosure.assess_disclosure(
        db, ACTOR, "RPT-2027-01", "DISC-1", "complete", "In report", "2027-02-10"
    )
    with db.write():
        db.execute(
            "UPDATE esg_disclosure_assessments SET signoff_status = 'signed', "
            "signed_by = assessed_by"
        )
    checks = checks_by_name(db)
    assert checks["esg_signoff_segregation"]["status"] == "fail"
