"""Portal health checks, export spec, migration and audit trail."""

from __future__ import annotations

from linenloop import export_spec_portal, health_portal, portal_orders, portal_sla, portal_usage
from linenloop.db import Database
from linenloop.health import health_report
from linenloop.migrations_portal import PORTAL_MIGRATIONS
from portal_seed import ACTOR, FEBRUARY, portal_world, sla_world


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_portal.portal_checks(db, tables)}


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in PORTAL_MIGRATIONS] == [54]
    script = PORTAL_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 16


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_portal.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_portal.TABLES) == 16


def test_health_checks_pass_on_clean_portal(db: Database) -> None:
    sla_world(db)
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        "2027-02-01T10:00",
        "2027-02-03",
        {"SHT-Q": 50, "TWL-B": 100},
    )
    portal_usage.snapshot_usage(db, ACTOR, "USE-2027-02", "HTL-01", *FEBRUARY)
    portal_sla.generate_pack(db, ACTOR, "SLA-2027-02", "HTL-01", *FEBRUARY)
    portal_sla.publish_pack(db, ACTOR, "SLA-2027-02", "2027-03-05")
    checks = checks_by_name(db)
    assert len(checks) == 14
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["portal_order_totals"]["status"] == "ok"
    assert checks["portal_usage_reconciliation"]["status"] == "ok"
    assert checks["portal_sla_line_counts"]["status"] == "ok"
    # The draft order awaiting submission is a warning, not a failure.
    assert checks["portal_orders_draft"]["status"] == "warn"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "portal_order_totals" in names


def test_health_fails_on_corruption(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        "2027-02-01T10:00",
        "2027-02-03",
        {"SHT-Q": 50},
    )
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE portal_orders SET total_cents = 1 WHERE code = 'PO-1'")
    checks = checks_by_name(db)
    assert checks["portal_order_totals"]["status"] == "fail"
    assert checks["portal_order_line_amounts"]["status"] == "ok"


def test_mutations_are_audited_with_actor(db: Database) -> None:
    portal_world(db)
    portal_orders.create_order(
        db,
        ACTOR,
        "PO-1",
        "ORD-1",
        "C-1",
        "2027-02-01T10:00",
        "2027-02-03",
        {"SHT-Q": 50},
    )
    rows = db.query("SELECT actor, action FROM audit_log WHERE action LIKE 'portal%' ORDER BY id")
    actions = [(row["actor"], row["action"]) for row in rows]
    assert (ACTOR, "portal_account.create") in actions
    assert (ACTOR, "portal_order_rule.create") in actions
    assert (ACTOR, "portal_approval_policy.create") in actions
    assert (ACTOR, "portal_order.create") in actions
