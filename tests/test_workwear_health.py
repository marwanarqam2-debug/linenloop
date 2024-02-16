"""Workwear health checks, export spec shape and audit trail."""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    cost_models,
    cost_sensitivity,
    locker_assignments,
    personalisation_orders,
    ppe_escalations,
    ppe_issues,
)
from linenloop.db import Database
from linenloop.export_spec_workwear import TABLES
from linenloop.health_workwear import workwear_health_checks
from linenloop.migrations_workwear import WORKWEAR_MIGRATIONS
from workwear_seed import (
    CUSTOMER,
    MODEL_PARAMS,
    make_asset,
    make_banks,
    make_category,
    make_requirement,
    make_spec,
    seed_workwear,
)


def _checks(db: Database) -> dict[str, str]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check["status"] for check in workwear_health_checks(db, tables)}


def _seed_all(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    make_requirement(db)
    make_asset(db)
    ppe_issues.issue_asset(db, ACTOR, "ISS-1", "RESP-001", "W-1", "2027-01-10")
    make_spec(db)
    personalisation_orders.create_order(db, ACTOR, "ORD-1", "LOGO-1", "JKT-01", "2027-02-01")
    personalisation_orders.add_order_line(db, ACTOR, "ORD-1", text_content="Ada")
    personalisation_orders.set_order_status(db, ACTOR, "ORD-1", "pending_approval")
    personalisation_orders.set_order_status(db, "pat", "ORD-1", "approved")
    make_banks(db)
    locker_assignments.assign_locker(db, ACTOR, "ASG-1", "CLN-01", "W-1", "2027-01-10")
    cost_models.create_model(
        db, ACTOR, "MODEL-1", "Forge", dict(MODEL_PARAMS), customer_code=CUSTOMER
    )
    cost_models.set_model_status(db, ACTOR, "MODEL-1", "active")
    cost_sensitivity.create_scenario(db, ACTOR, "SCN-1", "MODEL-1", "Double", {"wearers": 100})


def test_health_checks_all_ok_on_consistent_data(db: Database) -> None:
    _seed_all(db)
    checks = _checks(db)
    assert len(checks) == 14
    # Expiry/inspection warnings depend on the wall clock (assets are
    # dated 2027, so they are not yet expired); invariants must pass.
    failures = {name: status for name, status in checks.items() if status == "fail"}
    assert failures == {}


def test_health_detects_broken_invariants(db: Database) -> None:
    _seed_all(db)
    # Raw writes: states the domain refuses to create, to prove the
    # doctor catches them if they ever arise.
    db.execute("UPDATE lockers SET status = 'available' WHERE code = 'CLN-01'")
    db.execute("UPDATE personalisation_orders SET total_cents = 1 WHERE code = 'ORD-1'")
    db.execute("UPDATE ppe_assets SET status = 'in_stock' WHERE code = 'RESP-001'")
    checks = _checks(db)
    assert checks["locker_assignments_locker_assigned"] == "fail"
    assert checks["personalisation_totals_match_lines"] == "fail"
    assert checks["ppe_open_issues_asset_issued"] == "fail"


def test_health_warns_on_overdue_escalation(db: Database) -> None:
    seed_workwear(db)
    make_category(db)
    ppe_escalations.open_escalation(
        db, ACTOR, "ESC-1", "W-1", "RESP", "missing", "2020-01-01", "2020-01-08"
    )
    checks = _checks(db)
    assert checks["ppe_escalations_overdue"] == "warn"


def test_export_spec_covers_every_workwear_table(db: Database) -> None:
    assert len(TABLES) == 17
    for table, columns in TABLES.items():
        actual = [str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")]
        assert list(columns) == actual, table
    # Parents before children for the foreign-key chains that matter.
    order = list(TABLES)
    assert order.index("ppe_categories") < order.index("ppe_assets")
    assert order.index("ppe_assets") < order.index("ppe_issues")
    assert order.index("personalisation_specs") < order.index("personalisation_orders")
    assert order.index("locker_banks") < order.index("lockers")
    assert order.index("collection_rounds") < order.index("collection_round_lines")
    assert order.index("cost_models") < order.index("cost_scenarios")


def test_migration_is_single_tuple() -> None:
    assert [version for version, _ in WORKWEAR_MIGRATIONS] == [42]


def test_audit_trail_records_mutations(db: Database) -> None:
    _seed_all(db)
    actions = {str(row["action"]) for row in db.query("SELECT DISTINCT action FROM audit_log")}
    expected = {
        "ppe_category.add",
        "ppe_requirement.add",
        "ppe_asset.add",
        "ppe_issue.issue",
        "personalisation_spec.add",
        "personalisation_spec.status",
        "personalisation_order.create",
        "personalisation_order.line",
        "personalisation_order.status",
        "locker_bank.add",
        "locker.generate",
        "locker_assignment.assign",
        "cost_model.create",
        "cost_model.status",
        "cost_scenario.create",
    }
    assert expected <= actions
    actors = db.query(
        "SELECT actor FROM audit_log WHERE action = 'personalisation_order.status' ORDER BY id"
    )
    assert [row["actor"] for row in actors] == [ACTOR, "pat"]
