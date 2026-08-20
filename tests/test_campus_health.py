"""Campus health checks, export spec and audit trail."""

from __future__ import annotations

from campus_seed import settled_world
from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_campus import campus_checks

CAMPUS_TABLES = {
    "campus_institutions",
    "campus_terms",
    "campus_halls",
    "campus_teams",
    "campus_fittings",
    "campus_credit_accounts",
    "campus_lost_property",
    "campus_waves",
    "campus_fixtures",
    "campus_credit_entries",
    "campus_charge_runs",
    "campus_charge_lines",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in campus_checks(db, table_names(db))}


def test_health_clean_world_has_no_failures(db: Database) -> None:
    settled_world(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["campus_hall_programme"]["status"] == "ok"
    assert checks["campus_charge_run_reconcile"]["status"] == "ok"
    assert checks["campus_credit_balance"]["status"] == "ok"


def test_health_catches_corrupt_rows(db: Database) -> None:
    # Raw writes the domain refuses, to prove the doctor notices.
    settled_world(db)
    db.execute("UPDATE campus_halls SET par_sets = 1 WHERE code = 'HALL-A'")
    db.execute("UPDATE campus_credit_accounts SET balance_cents = 999 WHERE code = 'ACC-1'")
    checks = _by_name(db)
    assert checks["campus_hall_programme"]["status"] == "fail"
    assert checks["campus_credit_balance"]["status"] == "fail"

    db.execute("UPDATE campus_charge_lines SET amount_cents = 1 WHERE target_code = 'HALL-A'")
    db.execute("UPDATE campus_waves SET confirmed_by = created_by WHERE code = 'WAVE-ARR'")
    checks = _by_name(db)
    assert checks["campus_charge_run_reconcile"]["status"] == "fail"
    assert checks["campus_wave_terms"]["status"] == "fail"

    db.execute("UPDATE campus_fixtures SET kits_lost = 5 WHERE code = 'FIX-1'")
    db.execute("UPDATE campus_lost_property SET claimed_on = '2027-12-01' WHERE code = 'LOST-1'")
    checks = _by_name(db)
    assert checks["campus_fixture_kit"]["status"] == "fail"
    assert checks["campus_lost_claim_window"]["status"] == "fail"


def test_export_spec_covers_tables(db: Database) -> None:
    assert EXPORT_VERSION == 70
    assert set(TABLES) >= CAMPUS_TABLES
    for table in CAMPUS_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_mutations_are_audited(db: Database) -> None:
    settled_world(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'campus%'")
    }
    assert "campus_institution.create" in actions
    assert "campus_wave.status" in actions
    assert "campus_fixture.return" in actions
    assert "campus_credit_account.topup" in actions
    assert "campus_charge_run.post" in actions
    actors = {
        str(row["actor"])
        for row in db.query("SELECT actor FROM audit_log WHERE action = 'campus_charge_run.status'")
    }
    assert "jo" in actors
