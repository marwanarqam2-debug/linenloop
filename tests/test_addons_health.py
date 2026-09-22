"""Addons health checks, export spec and audit trail."""

from __future__ import annotations

from addons_seed import addons_world
from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_addons import addons_checks

ADDONS_TABLES = {
    "addons_api_versions",
    "addons_listings",
    "addons_listing_versions",
    "addons_api_changes",
    "addons_reviews",
    "addons_review_checks",
    "addons_manifests",
    "addons_permissions",
    "addons_installations",
    "addons_usage",
    "addons_revenue",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in addons_checks(db, table_names(db))}


def test_health_clean_world_has_no_failures(db: Database) -> None:
    addons_world(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["addons_manifest_risk"]["status"] == "ok"
    assert checks["addons_revenue_split"]["status"] == "ok"
    assert checks["addons_review_decision"]["status"] == "ok"


def test_health_catches_corrupt_rows(db: Database) -> None:
    # Raw writes the domain refuses, to prove the doctor notices.
    addons_world(db)
    db.execute("UPDATE addons_manifests SET risk_bps = 1 WHERE code = 'MAN-1'")
    db.execute("UPDATE addons_revenue SET publisher_cents = 1 WHERE code = 'SET-1'")
    checks = _by_name(db)
    assert checks["addons_manifest_risk"]["status"] == "fail"
    assert checks["addons_revenue_split"]["status"] == "fail"

    db.execute("UPDATE addons_usage SET overage_cents = 0 WHERE code = 'USE-1'")
    db.execute("UPDATE addons_reviews SET decided_by = submitted_by WHERE code = 'REV-1'")
    checks = _by_name(db)
    assert checks["addons_usage_overage"]["status"] == "fail"
    assert checks["addons_review_decision"]["status"] == "fail"


def test_export_spec_covers_tables(db: Database) -> None:
    assert EXPORT_VERSION == 73
    assert set(TABLES) >= ADDONS_TABLES
    for table in ADDONS_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_mutations_are_audited(db: Database) -> None:
    addons_world(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'addons%'")
    }
    assert "addons_listing.create" in actions
    assert "addons_manifest.approved" in actions
    assert "addons_review.approved" in actions
    assert "addons_installation.create" in actions
    assert "addons_usage.close" in actions
    assert "addons_revenue.pay" in actions
    actors = {
        str(row["actor"])
        for row in db.query("SELECT actor FROM audit_log WHERE action = 'addons_review.approved'")
    }
    assert actors == {"jo"}
