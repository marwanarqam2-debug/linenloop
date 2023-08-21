"""Business continuity: plans, dependencies, exercises, findings, currency."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import bcp_exercises as ex
from linenloop import bcp_plans as bcp
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def add_plan(db: Database, code: str = "BCP-WASH", **kw: object) -> dict[str, object]:
    args: dict[str, object] = {
        "title": "Wash hall recovery",
        "process": "washing",
        "rto_minutes": 480,
        "review_due_on": "2027-12-01",
        "recovery_strategy": "Divert volume to sister plant",
    }
    args.update(kw)
    return bcp.add_plan(db, ACTOR, code, **args)  # type: ignore[arg-type]


def test_plan_objectives_validated(db: Database) -> None:
    make_plant(db)
    plan = add_plan(db, plant_code="NORTH", rpo_minutes=60, max_tolerable_downtime_minutes=1440)
    assert plan["plant_code"] == "NORTH"
    assert plan["status"] == "draft"
    with pytest.raises(ConflictError, match="exceeds the maximum tolerable"):
        add_plan(db, "BCP-X", rto_minutes=2000, max_tolerable_downtime_minutes=1440)


def test_activation_requires_strategy(db: Database) -> None:
    add_plan(db, recovery_strategy="")
    with pytest.raises(ConflictError, match="no recovery strategy"):
        bcp.set_plan_status(db, ACTOR, "BCP-WASH", "active")
    add_plan(db, "BCP-2")
    assert bcp.set_plan_status(db, ACTOR, "BCP-2", "active")["status"] == "active"


def test_plan_review_moves_dates_and_version(db: Database) -> None:
    add_plan(db)
    plan = bcp.review_plan(db, ACTOR, "BCP-WASH", "2027-06-01", "2027-12-01", "2")
    assert plan["last_reviewed_on"] == "2027-06-01"
    assert plan["version_label"] == "2"
    with pytest.raises(ConflictError, match="next review date must be after"):
        bcp.review_plan(db, ACTOR, "BCP-WASH", "2027-06-01", "2027-06-01")


def test_dependencies_and_cycle_detection(db: Database) -> None:
    add_plan(db, "BCP-A")
    add_plan(db, "BCP-B", process="dispatch")
    add_plan(db, "BCP-C", process="invoicing")
    dep = bcp.add_dependency(
        db,
        ACTOR,
        "DEP-1",
        "BCP-A",
        "plan",
        "Dispatch plan",
        dependency_plan_code="BCP-B",
        criticality="critical",
    )
    assert dep["dependency_plan_code"] == "BCP-B"
    bcp.add_dependency(
        db, ACTOR, "DEP-2", "BCP-B", "plan", "Invoicing plan", dependency_plan_code="BCP-C"
    )
    with pytest.raises(ConflictError, match="circular"):
        bcp.add_dependency(
            db, ACTOR, "DEP-3", "BCP-C", "plan", "Wash plan", dependency_plan_code="BCP-A"
        )
    with pytest.raises(ConflictError, match="cannot depend on itself"):
        bcp.add_dependency(
            db, ACTOR, "DEP-4", "BCP-A", "plan", "Self", dependency_plan_code="BCP-A"
        )
    with pytest.raises(ConflictError, match="must name the plan"):
        bcp.add_dependency(db, ACTOR, "DEP-5", "BCP-A", "plan", "Unnamed")
    assert bcp.get_plan(db, "BCP-A")["critical_dependencies"] == 1
    assert [d["code"] for d in bcp.list_dependencies(db, "BCP-A")] == ["DEP-1"]


def test_dependency_risks_single_point_of_failure(db: Database) -> None:
    add_plan(db, "BCP-A")
    add_plan(db, "BCP-B", process="dispatch")
    for plan in ("BCP-A", "BCP-B"):
        bcp.set_plan_status(db, ACTOR, plan, "active")
        bcp.add_dependency(
            db,
            ACTOR,
            f"DEP-{plan[-1]}",
            plan,
            "utility",
            "Water supply",
            criticality="critical",
            recovery_minutes=240,
        )
    bcp.add_dependency(
        db,
        ACTOR,
        "DEP-G",
        "BCP-A",
        "utility",
        "Gas",
        criticality="critical",
        workaround="Electric backup boiler",
    )
    rows = bcp.dependency_risks(db)
    assert len(rows) == 1
    assert rows[0]["name"] == "Water supply"
    assert rows[0]["plans"] == 2
    assert rows[0]["without_workaround"] == 2
    assert rows[0]["single_point_of_failure"] is True


def test_exercise_conduct_and_rto_gate(db: Database) -> None:
    add_plan(db)
    bcp.set_plan_status(db, ACTOR, "BCP-WASH", "active")
    ex.schedule_exercise(db, ACTOR, "EX-1", "BCP-WASH", "functional", "2027-03-01")
    with pytest.raises(ConflictError, match="missed the plan objective"):
        ex.conduct_exercise(db, ACTOR, "EX-1", "2027-03-01", "pass", achieved_rto_minutes=600)
    done = ex.conduct_exercise(
        db, ACTOR, "EX-1", "2027-03-01", "partial", participants=12, achieved_rto_minutes=600
    )
    assert done["status"] == "completed"
    assert done["rto_met"] is False
    with pytest.raises(StateError, match="cannot be conducted"):
        ex.conduct_exercise(db, ACTOR, "EX-1", "2027-03-02", "pass")
    ex.schedule_exercise(db, ACTOR, "EX-2", "BCP-WASH", "tabletop", "2027-09-01")
    ex.cancel_exercise(db, ACTOR, "EX-2")
    assert [e["code"] for e in ex.list_exercises(db, status="completed")] == ["EX-1"]


def test_finding_lifecycle_with_segregation(db: Database) -> None:
    add_plan(db)
    ex.schedule_exercise(db, ACTOR, "EX-1", "BCP-WASH", "tabletop", "2027-03-01")
    ex.conduct_exercise(db, ACTOR, "EX-1", "2027-03-01", "partial")
    finding = ex.add_finding(
        db, ACTOR, "BF-1", "EX-1", "major", "Call tree out of date", "2027-04-01"
    )
    assert finding["plan_code"] == "BCP-WASH"
    with pytest.raises(ConflictError, match="due before the exercise"):
        ex.add_finding(db, ACTOR, "BF-2", "EX-1", "minor", "Early", "2027-02-01")
    ex.set_finding_status(db, ACTOR, "BF-1", "in_progress")
    ex.set_finding_status(db, ACTOR, "BF-1", "resolved", on="2027-03-20")
    with pytest.raises(ConflictError, match="second person"):
        ex.set_finding_status(db, ACTOR, "BF-1", "verified")
    verified = ex.set_finding_status(db, "pat", "BF-1", "verified", on="2027-03-25")
    assert verified["verified_by"] == "pat"
    assert ex.list_findings(db, status="verified")[0]["code"] == "BF-1"


def test_plan_currency_flags(db: Database) -> None:
    add_plan(db, "BCP-OK")
    add_plan(db, "BCP-STALE", process="dispatch", review_due_on="2027-01-01")
    for plan in ("BCP-OK", "BCP-STALE"):
        bcp.set_plan_status(db, ACTOR, plan, "active")
    ex.schedule_exercise(db, ACTOR, "EX-1", "BCP-OK", "tabletop", "2027-02-01")
    ex.conduct_exercise(db, ACTOR, "EX-1", "2027-02-01", "pass", achieved_rto_minutes=300)
    rows = {row["code"]: row for row in ex.plan_currency(db, "2027-03-01")}
    assert rows["BCP-OK"]["current"] is True
    assert rows["BCP-OK"]["exercise_age_days"] == 28
    assert rows["BCP-STALE"]["current"] is False
    assert rows["BCP-STALE"]["review_overdue"] is True
    assert rows["BCP-STALE"]["exercise_stale"] is True
    assert rows["BCP-STALE"]["last_exercise_on"] is None


def test_currency_open_overdue_finding(db: Database) -> None:
    add_plan(db)
    bcp.set_plan_status(db, ACTOR, "BCP-WASH", "active")
    ex.schedule_exercise(db, ACTOR, "EX-1", "BCP-WASH", "tabletop", "2027-02-01")
    ex.conduct_exercise(db, ACTOR, "EX-1", "2027-02-01", "pass")
    ex.add_finding(db, ACTOR, "BF-1", "EX-1", "critical", "No backup boiler", "2027-02-15")
    row = ex.plan_currency(db, "2027-03-01")[0]
    assert row["open_findings"] == 1
    assert row["overdue_findings"] == 1
    assert row["current"] is False
