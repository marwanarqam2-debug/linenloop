"""Depot overview readiness, doctor checks and the export spec."""

from __future__ import annotations

from conftest import ACTOR, table_names
from depot_seed import SECOND, agency_out, depot_world, inspected_cold, peak_plan
from linenloop import depot_agency, depot_cold_ops, depot_demand, depot_overview, depot_welfare
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_depot import depot_checks


def test_overview_ready_when_nothing_outstanding(db: Database) -> None:
    depot_world(db)
    inspected_cold(db)
    depot_welfare.record_count(db, ACTOR, "CNT-1", "WEL-1", "2027-01-06", 200, 60, 40)
    overview = depot_overview.depot_overview(db, "2027-02-01")
    assert overview["active_depots"] == 2
    assert overview["shift_headcount"] == 65
    assert overview["inspections_overdue"] == 0
    assert overview["ready"] is True


def test_overview_not_ready_reasons(db: Database) -> None:
    depot_world(db)
    # No inspection yet: overdue at any as-of date.
    overview = depot_overview.depot_overview(db, "2027-02-01")
    assert overview["inspections_overdue"] == 1
    assert overview["ready"] is False
    inspected_cold(db)
    agency_out(db)
    depot_agency.return_kit(db, ACTOR, "AGI-1", 3, "2027-12-24")
    depot_welfare.record_count(db, ACTOR, "CNT-1", "WEL-1", "2027-12-20", 150, 70, 60)
    peak_plan(db)
    depot_demand.confirm_plan(db, SECOND, "PEAK-1", "2027-10-15")
    depot_demand.add_charge_run(db, ACTOR, "CHG-1", "November", "2027-11-01", "2027-11-30", 1000)
    overview = depot_overview.depot_overview(db, "2027-12-28")
    assert overview["agency_balance_cents"] == 225
    assert overview["towel_services_short"] == 1
    assert overview["peak_plans_short_kits"] == 1
    assert overview["draft_charge_runs"] == 1
    assert overview["ready"] is False


def test_health_clean_then_catches_corruption(db: Database) -> None:
    depot_world(db)
    inspected_cold(db)
    peak_plan(db)
    depot_demand.confirm_plan(db, SECOND, "PEAK-1", "2027-10-15")
    depot_cold_ops.record_rotation(
        db, ACTOR, "ROT-1", "COLD-1", "WH-01", "2027-01-05", 4, 265, rest_minutes=40
    )
    checks = depot_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []
    warned = {check["name"] for check in checks if check["status"] == "warn"}
    assert "depot_rotation_breaches" in warned
    assert "depot_peak_short_kits" in warned
    # Corrupt totals the domain would never write; the doctor must
    # catch them. Raw updates are the point of the test.
    db.execute(
        "UPDATE depot_uniform_programmes SET weekly_set_charge_cents = weekly_set_charge_cents + 1"
    )
    db.execute("UPDATE depot_cold_programmes SET total_clo_milli = total_clo_milli - 500")
    checks = depot_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "depot_uniform_totals" in failed
    assert "depot_cold_clo" in failed


def test_export_spec_covers_depot_tables(db: Database) -> None:
    assert EXPORT_VERSION == 68
    depot_tables = {
        "depot_sites",
        "depot_shift_patterns",
        "depot_uniform_programmes",
        "depot_uniform_lines",
        "depot_uniform_issues",
        "depot_cold_programmes",
        "depot_cold_garments",
        "depot_cold_rotations",
        "depot_cold_inspections",
        "depot_agency_kits",
        "depot_agency_kit_lines",
        "depot_agency_issues",
        "depot_welfare_services",
        "depot_welfare_counts",
        "depot_peak_plans",
        "depot_peak_lines",
        "depot_charge_runs",
        "depot_charge_lines",
    }
    assert depot_tables <= set(TABLES)
    for table in depot_tables:
        columns = {row["name"] for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
