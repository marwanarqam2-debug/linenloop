"""Maritime health checks, export spec, migration and audit trail."""

from __future__ import annotations

import pytest

from linenloop import export_spec_maritime, health_maritime, maritime_billing
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_maritime import MARITIME_MIGRATIONS
from maritime_seed import ACTOR, seed_all_closed, seed_turnaround


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_maritime.maritime_checks(db, tables)}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in MARITIME_MIGRATIONS] == [49]
    script = MARITIME_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 19


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_maritime.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_maritime.TABLES) == 19


def test_health_checks_pass_on_clean_maritime(db: Database) -> None:
    seed_all_closed(db)
    maritime_billing.run_billing(
        db, ACTOR, "BILL-1", "2027-06-01", "2027-06-30", "operator=70,port=30"
    )
    checks = checks_by_name(db)
    assert len(checks) == 16
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["maritime_turnaround_feasibility"]["status"] == "ok"
    assert checks["maritime_billing_reconciliation"]["status"] == "ok"
    # Closed flight losses and the draft run are warnings, not failures.
    assert checks["maritime_flights_with_loss"]["status"] == "warn"
    assert checks["maritime_billing_draft"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "maritime_billing_reconciliation" in names


def test_health_warns_on_infeasible_and_fails_on_corruption(db: Database) -> None:
    seed_turnaround(db)
    checks = checks_by_name(db)
    assert checks["maritime_turnarounds_open"]["status"] == "warn"
    assert checks["maritime_turnarounds_infeasible"]["status"] == "ok"
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE maritime_turnarounds SET shortfall_pieces = 999 WHERE code = 'TA-1'")
    checks = checks_by_name(db)
    assert checks["maritime_turnaround_feasibility"]["status"] == "fail"


def test_health_fails_on_billing_and_flight_corruption(db: Database) -> None:
    seed_all_closed(db)
    maritime_billing.run_billing(db, ACTOR, "BILL-1", "2027-06-01", "2027-06-30", "operator=1")
    with db.write():
        db.execute(
            "UPDATE maritime_billing_lines SET amount_cents = 1 WHERE service_kind = 'flight'"
        )
        db.execute("UPDATE maritime_flight_services SET loss_count = 0 WHERE code = 'FL-1'")
        db.execute("UPDATE maritime_depot_cycles SET lost_sets = 0 WHERE code = 'CY-1'")
    checks = checks_by_name(db)
    assert checks["maritime_billing_reconciliation"]["status"] == "fail"
    assert checks["maritime_flight_loss_arithmetic"]["status"] == "fail"
    assert checks["maritime_cycle_arithmetic"]["status"] == "fail"


def test_mutations_are_audited_with_actor(db: Database) -> None:
    seed_all_closed(db)
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'maritime%' ORDER BY id")
    actions = [(row["actor"], row["action"]) for row in rows]
    assert (ACTOR, "maritime_port.create") in actions
    assert (ACTOR, "maritime_vessel.create") in actions
    assert (ACTOR, "maritime_turnaround.create") in actions
    assert (ACTOR, "maritime_turnaround.complete") in actions
    assert (ACTOR, "maritime_flight_service.close") in actions
    assert (ACTOR, "maritime_depot_cycle.close") in actions
    from linenloop import maritime_ports

    with pytest.raises(Exception, match="actor is required"):
        maritime_ports.add_port(db, "", "NEW", "New", "GB", 1, 100, 1)
