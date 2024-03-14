"""Supply-chain doctor checks, audit trail and export spec shape."""

from __future__ import annotations

from conftest import ACTOR
from linenloop import export_spec_supply, health_supply, returns_grading, trolley_maintenance
from linenloop.db import Database
from supply_seed import book, seed_base, seed_centre, seed_counted_intake, seed_dock, seed_trolley


def _checks(db: Database) -> dict[str, dict[str, object]]:
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    return {str(check["name"]): check for check in health_supply.supply_health_checks(db, tables)}


def test_health_clean_then_warnings(db: Database) -> None:
    seed_dock(db)
    checks = _checks(db)
    assert len(checks) == 16
    assert all(check["status"] == "ok" for check in checks.values())
    book(db)
    from linenloop import dock_appointment_flow

    dock_appointment_flow.advance_appointment(db, ACTOR, "APT-1", "confirm", "2027-01-31T09:00")
    dock_appointment_flow.advance_appointment(
        db, ACTOR, "APT-1", "no_show", "2027-02-01T08:30", reason="never arrived"
    )
    checks = _checks(db)
    assert checks["dock_appointments_no_shows"]["status"] == "warn"
    assert checks["dock_appointments_overlap"]["status"] == "ok"


def test_health_detects_corruption(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    # Raw insert: the domain refuses a lost trolley with a location,
    # so corruption is seeded directly to prove the doctor catches it.
    db.execute(
        "UPDATE trolleys SET status = 'lost', location_kind = 'unknown',"
        " location_plant_id = home_plant_id WHERE code = 'TRL-1'"
    )
    checks = _checks(db)
    assert checks["trolleys_lost"]["status"] == "warn"
    db.execute(
        "UPDATE trolleys SET location_kind = 'customer',"
        " location_customer_id = NULL WHERE code = 'TRL-1'"
    )
    checks = _checks(db)
    assert checks["trolleys_location_mismatch"]["status"] == "fail"


def test_audit_trail_records_mutations(db: Database) -> None:
    seed_centre(db)
    seed_counted_intake(db)
    returns_grading.grade_line(
        db,
        ACTOR,
        "RET-1",
        "SHT-Q",
        {"a": 70, "b": 20, "c": 6, "d": 4},
        "2027-02-01T11:00",
        reason="torn",
    )
    returns_grading.route_dispositions(db, ACTOR, "RET-1", "none", "2027-02-01T12:00")
    actions = [
        str(row["action"])
        for row in db.query("SELECT action FROM audit_log WHERE entity LIKE 'returns%' ORDER BY id")
    ]
    assert actions == [
        "returns_centre.add",
        "returns_intake.open",
        "returns_intake.line",
        "returns_intake.count",
        "returns_intake.grade",
        "returns_intake.route",
    ]
    actors = {str(row["actor"]) for row in db.query("SELECT actor FROM audit_log")}
    assert actors == {ACTOR}


def test_export_spec_covers_tables_in_dependency_order(db: Database) -> None:
    seed_dock(db)
    tables = list(export_spec_supply.TABLES)
    assert len(tables) == 15
    # Parents before children for the foreign keys that matter.
    assert tables.index("dock_doors") < tables.index("dock_appointments")
    assert tables.index("crossdock_lanes") < tables.index("crossdock_shipments")
    assert tables.index("crossdock_shipments") < tables.index("returns_intakes")
    assert tables.index("returns_intakes") < tables.index("returns_dispositions")
    assert tables.index("trolleys") < tables.index("trolley_movements")
    for table, columns in export_spec_supply.TABLES.items():
        actual = [str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")]
        assert list(columns) == actual, table


def test_trolley_loss_warns_in_health(db: Database) -> None:
    seed_base(db)
    seed_trolley(db)
    trolley_maintenance.advance_trolley(
        db, ACTOR, "TRL-1", "lost", "2027-02-01T09:00", reason="missing"
    )
    checks = _checks(db)
    assert checks["trolleys_lost"]["status"] == "warn"
    assert "1 trolley(s) lost" in str(checks["trolleys_lost"]["detail"])
