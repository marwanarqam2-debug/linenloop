"""Onboarding templates, plans, readiness gate and escalation."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import onboarding, onboarding_lifecycle, onboarding_plans
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


@pytest.fixture()
def template(db: Database) -> None:
    onboarding.add_template(db, ACTOR, "HOTEL-STD", "Hotel standard", "hotel")
    onboarding.add_template_task(
        db, ACTOR, "HOTEL-STD", 10, "Site survey", "operations", -14, gate=True
    )
    onboarding.add_template_task(
        db, ACTOR, "HOTEL-STD", 20, "Par levels agreed", "success", -7, gate=True
    )
    onboarding.add_template_task(db, ACTOR, "HOTEL-STD", 30, "Welcome pack", "success", 0)
    onboarding.add_template_task(
        db, ACTOR, "HOTEL-STD", 40, "Optional training", "customer", 7, required=False
    )


@pytest.fixture()
def plan(db: Database, template: None) -> None:
    make_customer(db)
    onboarding_plans.instantiate_plan(
        db, ACTOR, "OB-1", "HTL-01", "2027-02-01", owners={"success": "sam", "operations": "pat"}
    )


def test_template_tasks_and_flags(db: Database, template: None) -> None:
    row = onboarding.get_template(db, "HOTEL-STD")
    assert row["task_count"] == 4
    assert row["gate_tasks"] == 2
    assert [task["seq"] for task in row["tasks"]] == [10, 20, 30, 40]
    # A gate task is forced required even when required=False is passed.
    onboarding.add_template_task(
        db, ACTOR, "HOTEL-STD", 15, "Access check", "plant", -10, required=False, gate=True
    )
    tasks = onboarding.list_template_tasks(db, "HOTEL-STD")
    assert tasks[1]["seq"] == 15
    assert tasks[1]["required"] == 1
    assert tasks[1]["gate"] == 1


def test_template_validation(db: Database, template: None) -> None:
    with pytest.raises(ConflictError, match="already exists"):
        onboarding.add_template(db, ACTOR, "HOTEL-STD", "Again")
    with pytest.raises(ValidationError, match="customer kind"):
        onboarding.add_template(db, ACTOR, "X-1", "Bad kind", "castle")
    with pytest.raises(ConflictError, match="seq 10"):
        onboarding.add_template_task(db, ACTOR, "HOTEL-STD", 10, "Duplicate")
    with pytest.raises(ValidationError, match="owner role"):
        onboarding.add_template_task(db, ACTOR, "HOTEL-STD", 50, "Bad", "ceo")
    with pytest.raises(ValidationError, match="due offset"):
        onboarding.add_template_task(db, ACTOR, "HOTEL-STD", 50, "Bad", due_offset_days=-400)
    with pytest.raises(NotFoundError, match="no such onboarding template"):
        onboarding.get_template(db, "NOPE")


def test_template_retire_and_remove(db: Database, template: None) -> None:
    onboarding.remove_template_task(db, ACTOR, "HOTEL-STD", 40)
    assert onboarding.get_template(db, "HOTEL-STD")["task_count"] == 3
    with pytest.raises(NotFoundError, match="seq 40"):
        onboarding.remove_template_task(db, ACTOR, "HOTEL-STD", 40)
    onboarding.set_template_status(db, ACTOR, "HOTEL-STD", "retired")
    with pytest.raises(StateError, match="retired"):
        onboarding.add_template_task(db, ACTOR, "HOTEL-STD", 50, "Late")
    onboarding.set_template_status(db, ACTOR, "HOTEL-STD", "active")
    assert onboarding.list_templates(db, status="active")[0]["code"] == "HOTEL-STD"
    assert onboarding.list_templates(db, customer_kind="spa") == []


def test_template_for_kind(db: Database, template: None) -> None:
    assert onboarding.template_for_kind(db, "hotel")["code"] == "HOTEL-STD"  # type: ignore[index]
    assert onboarding.template_for_kind(db, "spa") is None
    onboarding.add_template(db, ACTOR, "GENERIC", "Generic")
    onboarding.add_template_task(db, ACTOR, "GENERIC", 10, "Kickoff")
    # Kind-specific beats generic; generic serves other kinds.
    assert onboarding.template_for_kind(db, "hotel")["code"] == "HOTEL-STD"  # type: ignore[index]
    assert onboarding.template_for_kind(db, "spa")["code"] == "GENERIC"  # type: ignore[index]
    onboarding.add_template(db, ACTOR, "HOTEL-ALT", "Hotel alt", "hotel")
    onboarding.add_template_task(db, ACTOR, "HOTEL-ALT", 10, "Kickoff")
    with pytest.raises(ConflictError, match="multiple active"):
        onboarding.template_for_kind(db, "hotel")


def test_plan_instantiation_copies_tasks_and_dates(db: Database, plan: None) -> None:
    row = onboarding_plans.get_plan(db, "OB-1")
    assert row["template_code"] == "HOTEL-STD"
    assert row["target_go_live_on"] == "2027-02-08"
    tasks = {task["seq"]: task for task in row["tasks"]}
    assert tasks[10]["due_on"] == "2027-01-18"
    assert tasks[10]["owner"] == "pat"
    assert tasks[20]["owner"] == "sam"
    assert tasks[40]["owner"] == ""
    assert row["progress"]["required_tasks"] == 3
    assert row["progress"]["percent_complete"] == 0.0


def test_plan_scope_guards(db: Database, template: None) -> None:
    make_customer(db)
    make_customer(db, "SPA-01", "Spa", kind="spa")
    make_item(db)
    make_contract(db)
    with pytest.raises(ConflictError, match="belongs to"):
        onboarding_plans.instantiate_plan(
            db, ACTOR, "OB-X", "SPA-01", "2027-02-01", contract_code="C-1"
        )
    with pytest.raises(ConflictError, match="is for hotel"):
        onboarding_plans.instantiate_plan(
            db, ACTOR, "OB-Y", "SPA-01", "2027-02-01", template_code="HOTEL-STD"
        )
    with pytest.raises(StateError, match="no active onboarding template"):
        onboarding_plans.instantiate_plan(db, ACTOR, "OB-Z", "SPA-01", "2027-02-01")
    row = onboarding_plans.instantiate_plan(
        db,
        ACTOR,
        "OB-C",
        "HTL-01",
        "2027-02-01",
        contract_code="C-1",
        target_go_live_on="2027-02-15",
    )
    assert row["contract_code"] == "C-1"
    assert row["target_go_live_on"] == "2027-02-15"
    with pytest.raises(ValidationError, match="owner role"):
        onboarding_plans.instantiate_plan(
            db, ACTOR, "OB-W", "HTL-01", "2027-02-01", owners={"ceo": "sam"}
        )


def test_readiness_gate(db: Database, plan: None) -> None:
    gate = onboarding_lifecycle.readiness(db, "OB-1", "2027-02-01")
    assert gate["ready"] is False
    assert [blocker["seq"] for blocker in gate["blockers"]] == [10, 20, 30]  # type: ignore[index]
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 10, "done", on="2027-01-20")
    # Skipping a gate task is recorded but does not open the gate.
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 20, "skipped", on="2027-02-01")
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 30, "skipped", on="2027-02-01")
    gate = onboarding_lifecycle.readiness(db, "OB-1", "2027-02-01")
    assert gate["ready"] is False
    assert len(gate["blockers"]) == 1  # type: ignore[arg-type]
    assert gate["blockers"][0]["reason"] == "gate task is skipped"  # type: ignore[index]
    with pytest.raises(StateError, match="not go-live ready"):
        onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "completed")
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 20, "done", on="2027-02-02")
    gate = onboarding_lifecycle.readiness(db, "OB-1", "2027-02-02")
    assert gate["ready"] is True
    assert gate["progress"]["percent_complete"] == 100.0  # type: ignore[index]
    done = onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "completed", on="2027-02-03")
    assert done["status"] == "completed"
    assert done["completed_on"] == "2027-02-03"
    with pytest.raises(StateError, match="frozen"):
        onboarding_plans.set_task_status(db, ACTOR, "OB-1", 40, "done")


def test_task_status_guards(db: Database, plan: None) -> None:
    with pytest.raises(NotFoundError, match="seq 99"):
        onboarding_plans.set_task_status(db, ACTOR, "OB-1", 99, "done")
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 30, "blocked", note="no access")
    with pytest.raises(StateError, match="already blocked"):
        onboarding_plans.set_task_status(db, ACTOR, "OB-1", 30, "blocked")
    row = onboarding_plans.assign_task(db, ACTOR, "OB-1", 30, "jo")
    assert row["tasks"][2]["owner"] == "jo"
    assert row["tasks"][2]["note"] == "no access"
    onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "on_hold")
    with pytest.raises(StateError, match="on hold"):
        onboarding_plans.set_task_status(db, ACTOR, "OB-1", 10, "done")
    onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "active")
    onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "cancelled")
    with pytest.raises(StateError, match="cannot move"):
        onboarding_lifecycle.set_plan_status(db, ACTOR, "OB-1", "active")


def test_overdue_escalation(db: Database, plan: None) -> None:
    rows = onboarding_lifecycle.overdue_tasks(db, "2027-01-20")
    # Seq 10 due 2027-01-18, gate: 2 days overdue escalates to manager.
    assert len(rows) == 1
    assert rows[0]["seq"] == 10
    assert rows[0]["days_overdue"] == 2
    assert rows[0]["escalation"] == "manager"
    rows = onboarding_lifecycle.overdue_tasks(db, "2027-02-05")
    by_seq = {row["seq"]: row for row in rows}
    assert by_seq[30]["escalation"] == "manager"  # 4 days, not a gate task
    assert by_seq[10]["escalation"] == "executive"
    onboarding_plans.set_task_status(db, ACTOR, "OB-1", 10, "done", on="2027-02-05")
    assert all(row["seq"] != 10 for row in onboarding_lifecycle.overdue_tasks(db, "2027-02-05"))
    assert onboarding_plans.list_plans(db, customer_code="HTL-01")[0]["code"] == "OB-1"
    assert onboarding_plans.list_plans(db, status="completed") == []
