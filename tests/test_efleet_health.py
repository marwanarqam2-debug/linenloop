"""Doctor checks and export coverage for the electric-fleet round."""

from __future__ import annotations

from conftest import ACTOR, table_names
from efleet_seed import efleet_world, night_session
from linenloop import efleet_battery, efleet_carbon, efleet_planning
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_efleet import efleet_checks

EFLEET_TABLES = {
    "efleet_evs",
    "efleet_chargers",
    "efleet_tariffs",
    "efleet_sessions",
    "efleet_charge_plans",
    "efleet_battery_checks",
    "efleet_route_plans",
    "efleet_assignments",
}


def test_health_efleet_checks(db: Database) -> None:
    efleet_world(db)
    night_session(db)
    efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-1",
        "EV-1",
        "CH-1",
        "2027-06-02T04:00",
        "2027-06-02T06:00",
        2000,
        8000,
    )
    efleet_battery.record_check(db, ACTOR, "BC-1", "EV-1", "2027-06-01", 10_000_000, 57_000)
    efleet_carbon.add_route_plan(db, ACTOR, "RP-1", "GRP-1", "EV-1", "NIGHT", 100_000)
    checks = efleet_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    # Corrupt a session cost the domain would never write; the
    # doctor must catch it. Raw update is the point of the test.
    db.execute("UPDATE efleet_sessions SET cost_cents = cost_cents + 1")
    checks = efleet_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "efleet_session_cost_carbon" in failed


def test_health_warns_on_infeasible_plan(db: Database) -> None:
    efleet_world(db)
    efleet_planning.plan_charge(
        db,
        ACTOR,
        "PL-1",
        "EV-1",
        "CH-1",
        "2027-06-02T05:50",
        "2027-06-02T06:00",
        2000,
        8000,
    )
    checks = efleet_checks(db, table_names(db))
    warned = {check["name"] for check in checks if check["status"] == "warn"}
    assert "efleet_plans_infeasible" in warned
    assert [check for check in checks if check["status"] == "fail"] == []


def test_export_spec_covers_efleet_tables(db: Database) -> None:
    assert EXPORT_VERSION == 63
    assert set(TABLES) >= EFLEET_TABLES
    for table in EFLEET_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
