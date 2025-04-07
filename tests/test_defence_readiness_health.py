"""Readiness scoring, overview, doctor checks and export shape."""

from __future__ import annotations

import pytest

from conftest import table_names
from defence_seed import ACTOR, REVIEWER, closed_deployment, issued_deployment, relief
from linenloop import defence_allocation, defence_readiness, defence_stockpiles
from linenloop.db import Database
from linenloop.errors import StateError
from linenloop.export_spec_defence import TABLES
from linenloop.health_defence import defence_checks


def test_readiness_scores_exact(db: Database) -> None:
    issued_deployment(db)
    defence_stockpiles.add_stockpile(
        db, ACTOR, "REG-1", "Regional store", "regional", "Depot 4", 1000
    )
    defence_stockpiles.set_stockpile_line(db, ACTOR, "REG-1", "BLANKET", 200)
    defence_stockpiles.record_movement(db, ACTOR, "REG-1", "BLANKET", "receipt", 100, "2027-03-02")
    snapshot = defence_readiness.generate_readiness(db, ACTOR, "READY-1", "2027-03-05")
    scores = {line["dimension"]: line["score_bps"] for line in snapshot["lines"]}
    assert scores == {
        "contract_coverage": 10_000,
        "kit_fill": 10_000,
        "uniform_currency": 10_000,
        "decon_clearance": 10_000,
        "stockpile_fill": 5000,
    }
    # Weighted: only stockpile fill (weight 20) is half.
    assert snapshot["overall_bps"] == 9000
    assert snapshot["ready"] is True
    assert snapshot["has_issues"] is False
    with pytest.raises(StateError, match="another operator"):
        defence_readiness.publish_readiness(db, ACTOR, "READY-1", "2027-03-06")
    published = defence_readiness.publish_readiness(db, REVIEWER, "READY-1", "2027-03-06")
    assert published["status"] == "published"


def test_readiness_empty_database_is_full_not_zero(db: Database) -> None:
    snapshot = defence_readiness.generate_readiness(db, ACTOR, "READY-0", "2027-01-01")
    assert snapshot["overall_bps"] == 10_000


def test_overview_flags_issues(db: Database) -> None:
    relief(db)
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    overview = defence_readiness.defence_overview(db, "2027-05-03")
    assert overview["has_issues"] is True
    assert overview["stockpile_shortfall_pieces"] == 100
    assert overview["relief_shortfall_pieces"] == 100
    assert overview["reserved_allocations"] == 1
    assert overview["overdue_issues"] == 0


def test_health_checks_pass_on_domain_state(db: Database) -> None:
    closed_deployment(db)
    checks = defence_checks(db, table_names(db))
    assert checks
    assert all(check["status"] == "ok" for check in checks), checks


def test_health_checks_catch_corruption(db: Database) -> None:
    closed_deployment(db)
    # Raw corruption the domain refuses to create: grading beyond issue.
    db.execute(
        "UPDATE defence_deployment_lines SET lost = lost + 1"
        " WHERE deployment_id = (SELECT id FROM defence_deployments"
        " WHERE code = 'DEP-1')"
    )
    checks = {c["name"]: c for c in defence_checks(db, table_names(db))}
    assert checks["defence_deployment_grading_bounds"]["status"] == "fail"
    assert checks["defence_deployment_closed_accounted"]["status"] == "fail"


def test_health_warns_on_reserved_allocation(db: Database) -> None:
    relief(db)
    defence_allocation.run_allocation(db, ACTOR, "ALLOC-1", "REG-1", "BLANKET", "2027-05-03")
    checks = {c["name"]: c for c in defence_checks(db, table_names(db))}
    assert checks["defence_allocations_reserved"]["status"] == "warn"
    assert checks["defence_relief_shortfall"]["status"] == "warn"
    assert all(c["status"] != "fail" for c in checks.values())


def test_export_spec_matches_schema(db: Database) -> None:
    tables = table_names(db)
    for table, columns in TABLES.items():
        assert table in tables, table
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
