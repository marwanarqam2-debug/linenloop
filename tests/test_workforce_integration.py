"""End to end: skills gate a bid, the award feeds payroll, doctor agrees."""

from __future__ import annotations

from conftest import ACTOR
from linenloop import absence_analytics as absence
from linenloop import overtime_optimisation as overtime
from linenloop import payroll_export, roster
from linenloop import payroll_prep as payroll
from linenloop import shift_awards as awards
from linenloop import shift_bidding as bidding
from linenloop import skills_gaps as gaps
from linenloop import skills_matrix as skills
from linenloop import workforce_reports as reports
from linenloop.db import Database
from linenloop.export_spec_workforce import TABLES as WORKFORCE_TABLES
from linenloop.health import health_report
from linenloop.portability import export_snapshot
from workforce_seed import assess, make_skill, seed_plant_staff


def test_full_workforce_flow(db: Database) -> None:
    seed_plant_staff(db, "WSH-1", "WSH-2")
    make_skill(db)
    skills.add_requirement(
        db,
        ACTOR,
        "REQ-1",
        "WASH",
        "washer_operator",
        3,
        "2027-01-01",
        plant_code="NORTH",
        min_holders=1,
    )
    assess(db, "WSH-1", 4)
    assess(db, "WSH-2", 2)
    assert gaps.gap_report(db, "2027-03-01")[0]["state"] == "met"

    # Sickness cover: WSH-2 is absent, the open shift links the case,
    # and only the skill holder can win it.
    absence.report_absence(db, ACTOR, "ABS-1", "WSH-2", "sick", "2027-03-08", "2027-03-08")
    bidding.post_open_shift(
        db,
        ACTOR,
        "OPEN-1",
        "washer_operator",
        "2027-03-08T06:00",
        "2027-03-08T14:00",
        plant_code="NORTH",
        skill_code="WASH",
        min_level=3,
        absence_code="ABS-1",
    )
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-2")
    result = awards.award_open_shift(db, ACTOR, "OPEN-1")
    assert [w["staff_code"] for w in result["winners"]] == ["WSH-1"]
    absence.assign_cover(db, ACTOR, "ABS-1", "WSH-1", cover_minutes=450)

    # The awarded roster shift is confirmed, then paid.
    roster.set_shift_status(db, ACTOR, "OPEN-1-WSH-1", "confirmed")
    run = payroll.prepare_run(db, ACTOR, "PAY-1", "2027-03-08", "2027-03-14")
    assert run["staff_count"] == 1 and run["paid_minutes"] == 450
    assert run["gross_cents"] == 15000
    payroll.set_run_status(db, ACTOR, "PAY-1", "finalised")
    exported = payroll_export.export_run(db, ACTOR, "PAY-1")
    assert payroll_export.verify_export(db, "PAY-1")["matches"] == 1
    assert len(exported["export_hash"]) == 64

    # Overtime plan for the same week sees the rostered 450 minutes.
    overtime.create_plan(
        db, ACTOR, "OT-1", "washer_operator", "2027-03-08", "2027-03-14", 2000, plant_code="NORTH"
    )
    gap = overtime.demand_gap(db, "OT-1")
    assert gap["rostered_minutes"] == 450 and gap["shortfall_minutes"] == 1550

    dashboard = reports.workforce_dashboard(db, "2027-03-31", "2027-03-01", "2027-03-31")
    assert dashboard["active_staff"] == 2
    assert dashboard["absence_cases"] == 1
    assert dashboard["payroll_gross_cents"] == 15000


def test_export_snapshot_carries_workforce_tables(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    make_skill(db)
    snapshot = export_snapshot(db)
    for table in WORKFORCE_TABLES:
        assert table in snapshot, table
    assert snapshot["workforce_skills"][0]["code"] == "WASH"
    assert snapshot["version"] == 37


def test_doctor_includes_workforce_checks(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    report = health_report(db)
    names = {check["name"] for check in report["checks"]}
    assert "staff_skills_level_range" in names
    assert "payroll_runs_export_hash" in names
    assert "absence_cases_shape" in names
    workforce = [
        c
        for c in report["checks"]
        if c["name"]
        in {
            "staff_skills_level_range",
            "skill_requirements_bounds",
            "open_shifts_shape",
            "open_shifts_over_awarded",
            "open_shifts_stale_pending",
            "shift_bids_awarded_without_award",
            "shift_bids_preference_range",
            "overtime_allocations_arithmetic",
            "overtime_plans_bounds",
            "payroll_lines_arithmetic",
            "payroll_runs_export_hash",
            "payroll_runs_totals",
            "absence_cases_shape",
            "absence_cases_covered_without_cover",
        }
    ]
    assert len(workforce) == 14
    assert all(check["status"] == "ok" for check in workforce)
    assert report["counts"]["workforce_skills"] == 0


def test_audit_trail_records_workforce_mutations(db: Database) -> None:
    seed_plant_staff(db, "WSH-1")
    make_skill(db)
    assess(db, "WSH-1", 3)
    bidding.post_open_shift(
        db,
        ACTOR,
        "OPEN-1",
        "washer_operator",
        "2027-03-08T06:00",
        "2027-03-08T14:00",
        plant_code="NORTH",
    )
    bidding.place_bid(db, ACTOR, "OPEN-1", "WSH-1")
    awards.award_open_shift(db, ACTOR, "OPEN-1")
    actions = [
        row["action"]
        for row in db.query(
            "SELECT action FROM audit_log WHERE action LIKE 'workforce.%' ORDER BY id"
        )
    ]
    assert actions == [
        "workforce.skill_add",
        "workforce.skill_assess",
        "workforce.open_shift_post",
        "workforce.bid_place",
        "workforce.open_shift_award",
    ]
    actors = {
        row["actor"]
        for row in db.query("SELECT actor FROM audit_log WHERE action LIKE 'workforce.%'")
    }
    assert actors == {ACTOR}
