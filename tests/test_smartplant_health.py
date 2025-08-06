"""Smart-plant health checks, export spec, migration and audit trail."""

from __future__ import annotations

import pytest

from linenloop import (
    export_spec_smartplant,
    health_smartplant,
    smartplant_alerts,
    smartplant_maintenance,
    smartplant_overview,
    smartplant_predict,
    smartplant_rollups,
    smartplant_twin_flow,
    smartplant_workorders,
)
from linenloop.db import SCHEMA_VERSION, Database
from linenloop.health import health_report
from linenloop.migrations_smartplant import SMARTPLANT_MIGRATIONS
from smartplant_seed import ACTOR, seeded, twin


def checks_by_name(db: Database) -> dict[str, dict]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {check["name"]: check for check in health_smartplant.smartplant_checks(db, tables)}


def full_seed(db: Database) -> None:
    seeded(db)
    twin(db)
    smartplant_rollups.build_rollups(
        db, ACTOR, "TEMP-1", "day", "2027-03-01T00:00:00", "2027-03-02T00:00:00"
    )
    smartplant_alerts.add_rule(
        db, ACTOR, "VIB-HI", "VIB-1", "bearing", "above", 5_000, sustain_samples=2
    )
    smartplant_alerts.evaluate_alerts(db, ACTOR)
    smartplant_maintenance.add_model(
        db,
        ACTOR,
        "VIB-TREND",
        "D-1",
        "Bearing wear",
        "trend",
        sensor_code="VIB-1",
        threshold_milli=8_000,
        window_samples=5,
        warn_remaining_hours=168,
        estimated_cost_cents=45_000,
    )
    smartplant_predict.assess_model(db, ACTOR, "ASM-1", "VIB-TREND", "2027-03-05T12:00:00")
    smartplant_workorders.generate_work_order(db, ACTOR, "WO-1", "VIB-TREND", "2027-03-08")
    smartplant_twin_flow.take_snapshot(
        db, ACTOR, "SNAP-1", "NORTH", "2027-03-01T08:00:00", 900, queues={"IRON": 400}
    )


def test_migration_is_one_contiguous_step() -> None:
    assert [version for version, _script in SMARTPLANT_MIGRATIONS] == [57]
    script = SMARTPLANT_MIGRATIONS[0][1]
    assert script.count("CREATE TABLE") == 15
    assert "REAL" not in script  # no float is stored anywhere in this schema


def test_export_spec_covers_every_new_table(db: Database) -> None:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    for table, columns in export_spec_smartplant.TABLES.items():
        assert table in tables
        actual = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(columns) == actual, table
    assert len(export_spec_smartplant.TABLES) == 15


def test_health_checks_pass_on_clean_smartplant(db: Database) -> None:
    full_seed(db)
    checks = checks_by_name(db)
    assert len(checks) == 14
    failures = [name for name, check in checks.items() if check["status"] == "fail"]
    assert failures == []
    assert checks["smartplant_rollup_recompute"]["status"] == "ok"
    assert checks["smartplant_snapshot_reconciliation"]["status"] == "ok"
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "smartplant_import_counter_mirror" in names
    assert report["schema_version"] == SCHEMA_VERSION


def test_health_fails_on_rollup_corruption(db: Database) -> None:
    full_seed(db)
    # Raw writes here because the domain refuses to create these
    # states; that refusal is exactly what the checks backstop.
    with db.write():
        db.execute("UPDATE smartplant_rollups SET sum_milli = sum_milli + 1")
    checks = checks_by_name(db)
    assert checks["smartplant_rollup_recompute"]["status"] == "fail"


def test_health_fails_on_snapshot_and_alert_corruption(db: Database) -> None:
    full_seed(db)
    with db.write():
        db.execute("UPDATE smartplant_twin_snapshots SET wip_pieces = 0 WHERE code = 'SNAP-1'")
        db.execute("UPDATE smartplant_alerts SET value_milli = 1")
    checks = checks_by_name(db)
    assert checks["smartplant_snapshot_reconciliation"]["status"] == "fail"
    assert checks["smartplant_alert_breach_and_stamps"]["status"] == "fail"


def test_health_fails_on_import_counter_corruption(db: Database, tmp_path) -> None:  # type: ignore[no-untyped-def]
    seeded(db)
    path = tmp_path / "g.csv"
    path.write_text(
        "sensor_code,observed_at,value_milli\nTEMP-1,2027-03-01T04:00:00,68000\n", encoding="utf-8"
    )
    from linenloop import smartplant_ingest

    smartplant_ingest.import_file(db, ACTOR, "IMP-1", str(path))
    assert checks_by_name(db)["smartplant_import_counter_mirror"]["status"] == "ok"
    with db.write():
        db.execute("UPDATE smartplant_import_batches SET rows_imported = 5 WHERE code = 'IMP-1'")
    checks = checks_by_name(db)
    assert checks["smartplant_import_counter_mirror"]["status"] == "fail"
    assert checks["smartplant_imports_partial"]["status"] == "ok"


def test_overview_digest_exact(db: Database) -> None:
    full_seed(db)
    overview = smartplant_overview.overview(db, "2027-03-10T00:00:00")
    assert overview["sensor_count"] == 3 and overview["readings"] == 11
    assert overview["models_by_risk_band"] == {
        "ok": 0,
        "watch": 0,
        "due": 1,
        "overdue": 0,
        "unknown": 0,
    }
    assert overview["open_work_orders"] == 1 and overview["overdue_work_orders"] == 1
    assert overview["open_alerts_by_severity"] == {"warning": 1}
    assert overview["calibration_due_count"] == 0
    assert overview["has_issues"] is True


def test_mutations_are_audited_with_actor(db: Database) -> None:
    full_seed(db)
    rows = db.query(
        "SELECT actor, action FROM audit_log WHERE action LIKE 'smartplant%' ORDER BY id"
    )
    actions = [(row["actor"], row["action"]) for row in rows]
    for expected in (
        (ACTOR, "smartplant_sensor.create"),
        (ACTOR, "smartplant_rollup.build"),
        (ACTOR, "smartplant_alert_rule.create"),
        (ACTOR, "smartplant_alert.create"),
        (ACTOR, "smartplant_model.create"),
        (ACTOR, "smartplant_assessment.create"),
        (ACTOR, "smartplant_work_order.create"),
        (ACTOR, "smartplant_twin_node.create"),
        (ACTOR, "smartplant_twin_snapshot.create"),
    ):
        assert expected in actions
    from linenloop import smartplant_sensors

    with pytest.raises(Exception, match="actor is required"):
        smartplant_sensors.add_sensor(db, "", "X-1", "NORTH", "x", "temperature_c", 0, 1000)
