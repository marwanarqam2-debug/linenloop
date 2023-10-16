"""Workforce reports: fairness, readiness, risks, dashboard."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli
from linenloop import absence_analytics as absence
from linenloop import shift_awards as awards
from linenloop import shift_bidding as bidding
from linenloop import skills_matrix as skills
from linenloop import workforce_reports as reports
from linenloop.db import Database
from workforce_seed import assess, make_skill, seed_plant_staff

START, END = "2027-03-01", "2027-03-31"


@pytest.fixture()
def seeded(db: Database) -> None:
    seed_plant_staff(db, "WSH-1", "WSH-2", "WSH-3")


def _award_one(db: Database, code: str, day: str, winner: str, loser: str) -> None:
    bidding.post_open_shift(
        db,
        ACTOR,
        code,
        "washer_operator",
        f"{day}T06:00",
        f"{day}T14:00",
        plant_code="NORTH",
        award_policy="preference",
    )
    bidding.place_bid(db, ACTOR, code, winner, 1)
    bidding.place_bid(db, ACTOR, code, loser, 2)
    awards.award_open_shift(db, ACTOR, code)


def test_fairness_report_exact(db: Database, seeded: None) -> None:
    _award_one(db, "OPEN-1", "2027-03-08", "WSH-1", "WSH-2")
    _award_one(db, "OPEN-2", "2027-03-09", "WSH-1", "WSH-3")
    rows = {row["staff_code"]: row for row in reports.fairness_report(db, START, END)}
    assert rows["WSH-1"]["bids"] == 2 and rows["WSH-1"]["awarded"] == 2
    assert rows["WSH-1"]["success_bps"] == 10000
    assert rows["WSH-2"]["rejected"] == 1 and rows["WSH-2"]["success_bps"] == 0
    assert rows["WSH-3"]["bids"] == 1
    assert rows["WSH-1"]["awards"] == 2 and rows["WSH-1"]["award_share_bps"] == 10000
    assert rows["WSH-1"]["award_cost_cents"] == 30000


def test_fairness_summary_gini(db: Database, seeded: None) -> None:
    summary = reports.fairness_summary(db, START, END)
    assert summary["bidders"] == 0 and summary["gini_bps"] == 0
    _award_one(db, "OPEN-1", "2027-03-08", "WSH-1", "WSH-2")
    summary = reports.fairness_summary(db, START, END)
    assert summary["bidders"] == 2 and summary["awards"] == 1
    assert summary["zero_award_bidders"] == 1 and summary["gini_bps"] == 5000
    assert summary["max_awards"] == 1 and summary["spread"] == 1


def test_readiness_by_role(db: Database, seeded: None) -> None:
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
        min_holders=2,
    )
    assess(db, "WSH-1", 4)
    rows = reports.readiness_report(db, "2027-03-01")
    assert rows == [
        {
            "role": "washer_operator",
            "requirements": 1,
            "met": 0,
            "gaps": 1,
            "holder_shortfall": 1,
            "worst_skill": "WASH",
            "worst_shortfall": 1,
            "readiness_bps": 0,
        }
    ]


def test_workforce_risks(db: Database, seeded: None) -> None:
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
    for index, day in enumerate(("01", "08", "15", "22")):
        absence.report_absence(
            db, ACTOR, f"ABS-{index}", "WSH-2", "sick", f"2027-03-{day}", f"2027-03-{day}"
        )
    bidding.post_open_shift(
        db,
        ACTOR,
        "OPEN-1",
        "washer_operator",
        "2027-03-10T06:00",
        "2027-03-10T14:00",
        plant_code="NORTH",
    )
    risks = reports.workforce_risks(db, "2027-03-31", START, END)
    assert len(risks["succession_risks"]) == 1
    assert len(risks["absence_triggers"]) == 1
    assert len(risks["at_risk_shifts"]) == 1
    assert risks["risk_count"] == 3


def test_dashboard_warnings(db: Database, seeded: None) -> None:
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
        min_holders=2,
    )
    dashboard = reports.workforce_dashboard(db, "2027-03-31", START, END)
    assert dashboard["active_staff"] == 3
    assert dashboard["skill_gaps"] == 1 and dashboard["holder_shortfall"] == 2
    assert dashboard["warnings"] == 1


def test_new_report_leaves_cli(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North plant")
    cli.add_staff("WSH-1", "Wren", "washer_operator", "--plant", "NORTH", "--hourly-rate", "20.00")
    cli.ok("workforce", "skill-add", "--code", "WASH", "--name", "Washing")
    cli.ok(
        "workforce",
        "requirement-add",
        "--code",
        "REQ-1",
        "--skill",
        "WASH",
        "--role",
        "washer_operator",
        "--min-level",
        "3",
        "--effective-from",
        "2027-01-01",
        "--plant",
        "NORTH",
    )
    assert cli("workforce", "succession", "--as-of", "2027-03-01") == 1
    cli.ok("workforce", "coverage", "--as-of", "2027-03-01")
    cli.ok("workforce", "bid-demand")
    cli.ok("workforce", "demand-by-role")
    assert (
        cli(
            "workforce",
            "risks",
            "--as-of",
            "2027-03-31",
            "--period-start",
            START,
            "--period-end",
            END,
        )
        == 1
    )
    cli.ok(
        "workforce",
        "plan-create",
        "--code",
        "OT-1",
        "--role",
        "washer_operator",
        "--period-start",
        "2027-03-01",
        "--period-end",
        "2027-03-07",
        "--demand-minutes",
        "600",
        "--plant",
        "NORTH",
    )
    cli.ok("workforce", "plan-scenarios", "OT-1", "--rates", "0,10000")
    assert cli("workforce", "plan-scenarios", "OT-1", "--rates", "abc") == 2
    cli.ok("workforce", "absence-rate", "--period-start", START, "--period-end", END)
    cli.ok("workforce", "triggers", "--period-start", START, "--period-end", END)


def test_gap_closure_plan_order(db: Database, seeded: None) -> None:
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
        min_holders=2,
    )
    assess(db, "WSH-1", 5, "2027-01-04", "2027-02-01")  # expired expert
    assess(db, "WSH-2", 2)  # one level below
    # WSH-3 missing entirely; shortfall is 2, so only two are named.
    plan = reports.gap_closure_plan(db, "2027-03-01")
    assert [(r["staff_code"], r["rank"], r["action"]) for r in plan] == [
        ("WSH-1", 1, "refresher assessment"),
        ("WSH-2", 2, "coached practice and reassessment"),
    ]
