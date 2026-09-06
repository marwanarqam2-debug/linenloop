"""Bid-desk health checks, export spec and audit trail."""

from __future__ import annotations

from biddesk_seed import lost_review
from conftest import table_names
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_biddesk import biddesk_checks

BIDDESK_TABLES = {
    "biddesk_blocks",
    "biddesk_opportunities",
    "biddesk_block_versions",
    "biddesk_block_usage",
    "biddesk_scorecards",
    "biddesk_scorecard_criteria",
    "biddesk_competitors",
    "biddesk_competitor_intel",
    "biddesk_checklists",
    "biddesk_checklist_items",
    "biddesk_reviews",
    "biddesk_lessons",
}


def _by_name(db: Database) -> dict[str, dict[str, object]]:
    return {str(check["name"]): check for check in biddesk_checks(db, table_names(db))}


def test_health_clean_world_has_no_failures(db: Database) -> None:
    lost_review(db)
    checks = _by_name(db)
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["biddesk_block_terms"]["status"] == "ok"
    assert checks["biddesk_review_gap"]["status"] == "ok"


def test_health_catches_corrupt_rows(db: Database) -> None:
    # Raw writes the domain refuses, to prove the doctor notices.
    lost_review(db)
    db.execute("UPDATE biddesk_block_versions SET approved_by = author WHERE code = 'BLK-QUAL-V1'")
    db.execute(
        "UPDATE biddesk_scorecard_criteria SET weight_bps = 1 WHERE criterion = 'capability'"
    )
    checks = _by_name(db)
    assert checks["biddesk_version_approval"]["status"] == "fail"
    assert checks["biddesk_scorecard_decision"]["status"] == "fail"

    db.execute("UPDATE biddesk_reviews SET price_gap_cents = 0 WHERE code = 'REV-1'")
    db.execute("UPDATE biddesk_block_usage SET used_on = '2028-01-01'")
    checks = _by_name(db)
    assert checks["biddesk_review_gap"]["status"] == "fail"
    assert checks["biddesk_usage_provenance"]["status"] == "fail"


def test_export_spec_covers_tables(db: Database) -> None:
    assert EXPORT_VERSION == 72
    assert set(TABLES) >= BIDDESK_TABLES
    for table in BIDDESK_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table


def test_mutations_are_audited(db: Database) -> None:
    lost_review(db)
    actions = {
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'biddesk%'")
    }
    assert "biddesk_block.create" in actions
    assert "biddesk_block_version.approve" in actions
    assert "biddesk_scorecard.decide" in actions
    assert "biddesk_checklist.submit" in actions
    assert "biddesk_review.create" in actions
    actors = {
        str(row["actor"])
        for row in db.query("SELECT actor FROM audit_log WHERE action = 'biddesk_scorecard.decide'")
    }
    assert actors == {"jo"}
