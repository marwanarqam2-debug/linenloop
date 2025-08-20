"""Pharma doctor checks and export-spec coverage."""

from __future__ import annotations

from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_pharma import pharma_checks
from pharma_seed import pharma_world, qualified_operator, released_batch

PHARMA_TABLES = {
    "pharma_cleanroom_grades",
    "pharma_programmes",
    "pharma_programme_garments",
    "pharma_gowning_qualifications",
    "pharma_gowning_attempts",
    "pharma_sterilisation_batches",
    "pharma_dose_records",
    "pharma_test_results",
    "pharma_capa_actions",
    "pharma_oos_investigations",
    "pharma_validation_protocols",
    "pharma_validation_steps",
    "pharma_deviations",
}


def test_health_pharma_checks_clean_world(db: Database) -> None:
    pharma_world(db)
    qualified_operator(db)
    released_batch(db)
    checks = pharma_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []


def test_health_catches_corrupt_batch_total(db: Database) -> None:
    pharma_world(db)
    released_batch(db)
    # Raw update is the point: state the domain would never write.
    db.execute("UPDATE pharma_sterilisation_batches SET total_cents = total_cents + 1")
    checks = pharma_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "pharma_batch_totals" in failed


def test_health_catches_release_segregation_breach(db: Database) -> None:
    pharma_world(db)
    released_batch(db)
    db.execute("UPDATE pharma_sterilisation_batches SET released_by = processed_by")
    checks = pharma_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "pharma_release_segregation" in failed


def test_health_catches_outcome_limit_disagreement(db: Database) -> None:
    pharma_world(db)
    released_batch(db)
    db.execute(
        "UPDATE pharma_test_results SET result_value = limit_value + 1"
        " WHERE test_kind = 'bioburden'"
    )
    checks = pharma_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "pharma_test_outcomes" in failed
    # The released batch now also carries a failing recorded result
    # only if outcome flips; outcome still says pass, so evidence
    # check keys off outcome and stays quiet -- the outcome check is
    # the one that must fire, and it does.


def test_health_warns_on_quarantine(db: Database) -> None:
    from pharma_seed import releasable_batch

    pharma_world(db)
    releasable_batch(db)
    checks = pharma_checks(db, table_names(db))
    warned = {check["name"] for check in checks if check["status"] == "warn"}
    assert "pharma_batches_quarantine" in warned
    assert [check for check in checks if check["status"] == "fail"] == []


def test_export_spec_covers_pharma_tables(db: Database) -> None:
    assert EXPORT_VERSION == 55
    assert set(TABLES) >= PHARMA_TABLES
    for table in PHARMA_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
