"""Construction doctor checks and export-spec coverage."""

from __future__ import annotations

from conftest import ACTOR, table_names
from construction_seed import (
    CHECKER,
    INSPECTOR,
    SETTLER,
    construction_world,
    hire_contract,
    subcontractor,
    welfare_unit,
)
from linenloop import (
    construction_garments,
    construction_offhire,
    construction_ppe,
    construction_reports,
    construction_sub_settle,
    construction_subs,
    construction_welfare,
)
from linenloop.db import Database
from linenloop.export_spec import EXPORT_VERSION, TABLES
from linenloop.health_construction import construction_checks

CONSTRUCTION_TABLES = {
    "construction_sites",
    "construction_crews",
    "construction_workers",
    "construction_garment_issues",
    "construction_ppe_checks",
    "construction_hire_items",
    "construction_hire_contracts",
    "construction_hire_inspections",
    "construction_subcontractors",
    "construction_sub_batches",
    "construction_sub_checks",
    "construction_welfare_units",
    "construction_welfare_services",
    "construction_site_charges",
    "construction_cost_allocations",
}


def _full_world(db: Database) -> None:
    construction_world(db)
    hire_contract(db)
    subcontractor(db)
    welfare_unit(db)
    construction_garments.issue_garments(
        db, ACTOR, "ISS-1", "W-001", "OVR-1", 5, "2027-02-01", soil_class="heavy"
    )
    construction_garments.return_garments(db, ACTOR, "ISS-1", "2027-02-08", 4, lost_quantity=1)
    construction_ppe.record_ppe_check(
        db, ACTOR, "PPE-1", "W-001", "respirator", "2027-01-15", "2027-07-15", "pass"
    )
    construction_offhire.inspect_hire(
        db, ACTOR, "INS-1", "HIRE-1", "checkout", "good", "2027-02-01", INSPECTOR
    )
    construction_offhire.inspect_hire(
        db,
        ACTOR,
        "INS-2",
        "HIRE-1",
        "offhire",
        "damaged",
        "2027-02-04",
        INSPECTOR,
        damage_cents=3000,
    )
    construction_offhire.settle_hire(db, SETTLER, "HIRE-1", "2027-02-05")
    construction_subs.send_batch(
        db, ACTOR, "BAT-1", "SUB-1", "SITE-1", 1000, "2027-02-01", "2027-02-03"
    )
    construction_subs.return_batch(db, ACTOR, "BAT-1", "2027-02-03", 980, rejected_pieces=30)
    construction_sub_settle.check_batch(db, ACTOR, "CHK-1", "BAT-1", 200, 16, "2027-02-04", CHECKER)
    construction_sub_settle.settle_batch(db, SETTLER, "BAT-1", "2027-02-05")
    construction_welfare.service_welfare_unit(
        db, ACTOR, "SVC-1", "WEL-1", "2027-01-05", towels_exchanged=40
    )
    construction_reports.add_site_charge(
        db, ACTOR, "CHG-1", "SITE-1", "2027-02-01", "2027-02-28", 100001
    )
    construction_reports.allocate_site_charge(db, SETTLER, "CHG-1", "2027-03-01")


def test_health_construction_checks_pass_on_clean_world(db: Database) -> None:
    _full_world(db)
    checks = construction_checks(db, table_names(db))
    assert checks
    assert [check for check in checks if check["status"] == "fail"] == []


def test_health_catches_corrupted_charge(db: Database) -> None:
    _full_world(db)
    # Corrupt an issue charge the domain would never write; the
    # doctor must catch it. Raw update is the point of the test.
    db.execute("UPDATE construction_garment_issues SET charge_cents = charge_cents + 1")
    checks = construction_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "construction_issue_charges" in failed


def test_health_catches_corrupted_allocation(db: Database) -> None:
    _full_world(db)
    db.execute(
        "UPDATE construction_cost_allocations SET amount_cents = amount_cents + 1"
        " WHERE id = (SELECT MIN(id) FROM construction_cost_allocations)"
    )
    checks = construction_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "construction_charge_allocation" in failed


def test_health_catches_self_settled_batch(db: Database) -> None:
    _full_world(db)
    db.execute(
        "UPDATE construction_sub_batches SET settled_by = created_by WHERE status = 'settled'"
    )
    checks = construction_checks(db, table_names(db))
    failed = {check["name"] for check in checks if check["status"] == "fail"}
    assert "construction_batch_settlement" in failed


def test_export_spec_covers_construction_tables(db: Database) -> None:
    assert EXPORT_VERSION == 59
    assert set(TABLES) >= CONSTRUCTION_TABLES
    for table in CONSTRUCTION_TABLES:
        columns = {str(row["name"]) for row in db.query(f"PRAGMA table_info({table})")}
        assert set(TABLES[table]) == columns, table
