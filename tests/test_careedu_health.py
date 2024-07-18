"""Care & education health checks, export spec, migration, audit."""

from __future__ import annotations

from careedu_seed import (
    ACTOR,
    bag_and_garment,
    care_home,
    collector,
    ready_collection,
    resident,
    segregation_rules,
)
from linenloop import careedu_safeguarding, export_spec_careedu, health_careedu
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_careedu import CAREEDU_MIGRATIONS


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {c["name"]: c for c in health_careedu.careedu_checks(db, tables)}


def test_migration_is_one_step_v46() -> None:
    assert [version for version, _ in CAREEDU_MIGRATIONS] == [46]
    assert CAREEDU_MIGRATIONS[0][1].count("CREATE TABLE") == 21


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_careedu.TABLES.items():
        assert table in tables
        actual = {str(r["name"]) for r in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_careedu.TABLES) == 21


def test_health_clean_on_seeded_care_home(db: Database) -> None:
    care_home(db)
    segregation_rules(db)
    resident(db)
    bag_and_garment(db)
    ready_collection(db)
    collector(db)
    careedu_safeguarding.add_handover(
        db, ACTOR, "HO-1", "COL-1", "COLR-1", "STAFF-2", 4, "2027-01-09"
    )
    checks = checks_by_name(db)
    assert len(checks) == 15
    failures = [n for n, c in checks.items() if c["status"] == "fail"]
    assert failures == []
    assert checks["careedu_charge_splits"]["status"] == "ok"
    assert checks["careedu_locker_occupancy"]["status"] == "ok"


def test_health_detects_corruption(db: Database) -> None:
    care_home(db)
    resident(db)
    # Raw corruption the domain refuses to write: split does not sum,
    # infectious collection not double-bagged.
    with db.write():
        db.execute(
            "INSERT INTO careedu_charges (code, institution_id, person_id, kind,"
            " amount_cents, person_cents, institution_cents, split_bps,"
            " period_start, period_end, created_by, created_at)"
            " SELECT 'BAD-1', institution_id, id, 'laundry', 1000, 1, 1, 4000,"
            " '2027-01-01', '2027-01-31', 'sam', '2027-01-01' FROM careedu_people"
        )
        db.execute(
            "INSERT INTO careedu_collections (code, institution_id, segregation,"
            " pieces, weight_grams, double_bagged, collected_on, due_on,"
            " created_by, created_at)"
            " SELECT 'BAD-2', id, 'infectious', 1, 100, 0, '2027-01-05',"
            " '2999-01-10', 'sam', '2027-01-05' FROM careedu_institutions"
        )
    checks = checks_by_name(db)
    assert checks["careedu_charge_splits"]["status"] == "fail"
    assert checks["careedu_infectious_double_bagged"]["status"] == "fail"


def test_doctor_includes_careedu_checks(db: Database) -> None:
    care_home(db)
    report = health_report(db)
    names = {c["name"] for c in report["checks"]}
    assert "careedu_charge_splits" in names
    assert "careedu_credit_negative" in names


def test_mutations_are_audited_with_actor(db: Database) -> None:
    care_home(db)
    resident(db)
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'careedu%' ORDER BY id")
    assert [r["action"] for r in rows] == [
        "careedu_institution.add",
        "careedu_person.add",
    ]
    assert all(r["actor"] == ACTOR for r in rows)
