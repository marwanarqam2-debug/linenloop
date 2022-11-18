"""Instance lifecycle: guards, completion, cancellation, queues."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import ACTOR
from linenloop import workflow_instances as instances
from linenloop import workflow_seed, workflows
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.staff import add_staff


@pytest.fixture()
def seeded(db: Database) -> Database:
    workflow_seed.seed_workflows(db, ACTOR)
    return db


def test_start_and_transition_to_completion(seeded: Database) -> None:
    started = instances.start_instance(
        seeded,
        ACTOR,
        "WI-1",
        "purchase_approval",
        "PO-1",
        context={"amount_cents": 5000},
        sla_hours=48,
        started_at="2027-01-01T09:00",
    )
    assert started["current_state"] == "submitted"
    assert started["status"] == "active"
    assert started["due_at"] == "2027-01-03T09:00:00"
    assert started["definition_code"] == "purchase_approval"
    assert started["context"] == {"amount_cents": 5000}
    actions = [row["action"] for row in instances.available_actions(seeded, "WI-1")]
    assert actions == ["begin_review", "withdraw"]
    instances.transition(seeded, "pat", "WI-1", "begin_review", at="2027-01-01T10:00")
    done = instances.transition(seeded, "pat", "WI-1", "approve", note="ok", at="2027-01-01T11:00")
    assert done["current_state"] == "approved"
    assert done["status"] == "completed"
    history = instances.instance_history(seeded, "WI-1")
    assert [(h["action"], h["from_state"], h["to_state"]) for h in history] == [
        ("start", "", "submitted"),
        ("begin_review", "submitted", "in_review"),
        ("approve", "in_review", "approved"),
    ]
    assert instances.available_actions(seeded, "WI-1") == []
    with pytest.raises(StateError, match="completed"):
        instances.transition(seeded, "pat", "WI-1", "reject")


def test_not_starter_guard(seeded: Database) -> None:
    instances.start_instance(seeded, ACTOR, "WI-1", "purchase_approval", "PO-1")
    instances.transition(seeded, ACTOR, "WI-1", "begin_review")
    with pytest.raises(StateError, match="started this instance"):
        instances.transition(seeded, ACTOR, "WI-1", "approve")
    # Rejection carries no such guard; the starter may withdraw via reject path.
    rejected = instances.transition(seeded, ACTOR, "WI-1", "reject")
    assert rejected["status"] == "completed"


def test_unknown_action_lists_available(seeded: Database) -> None:
    instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1")
    with pytest.raises(StateError, match="available: begin_review, withdraw"):
        instances.transition(seeded, ACTOR, "WI-1", "approve")


def test_duplicate_open_instance_for_entity_refused(seeded: Database) -> None:
    instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1")
    with pytest.raises(ConflictError, match="already has active instance WI-1"):
        instances.start_instance(seeded, "pat", "WI-2", "general", "GEN-1")
    instances.cancel_instance(seeded, ACTOR, "WI-1", "superseded")
    again = instances.start_instance(seeded, "pat", "WI-2", "general", "GEN-1")
    assert again["started_by"] == "pat"


def test_cancel_records_event_and_is_terminal(seeded: Database) -> None:
    instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1")
    cancelled = instances.cancel_instance(seeded, "pat", "WI-1", "no longer needed")
    assert cancelled["status"] == "cancelled"
    history = instances.instance_history(seeded, "WI-1")
    assert history[-1]["action"] == "cancel"
    assert history[-1]["note"] == "no longer needed"
    with pytest.raises(StateError, match="already cancelled"):
        instances.cancel_instance(seeded, "pat", "WI-1")


def test_start_validation(seeded: Database) -> None:
    with pytest.raises(StateError, match="no active version"):
        instances.start_instance(seeded, ACTOR, "WI-1", "missing_flow", "GEN-1")
    with pytest.raises(ValidationError, match="priority"):
        instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1", priority="whenever")
    with pytest.raises(ValidationError, match="either a due time or SLA"):
        instances.start_instance(
            seeded, ACTOR, "WI-1", "general", "GEN-1", due_at="2027-01-02T09:00", sla_hours=24
        )
    instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1")
    with pytest.raises(ConflictError, match="already exists"):
        instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-2")
    with pytest.raises(NotFoundError):
        instances.get_instance(seeded, "WI-404")


def _guarded_definition(db: Database) -> None:
    spec: dict[str, Any] = {
        "code": "guarded",
        "name": "Guarded",
        "entity_kind": "general",
        "states": [
            {"key": "open", "initial": True},
            {"key": "done", "terminal": True},
            {"key": "escalated"},
        ],
        "transitions": [
            {
                "from": "open",
                "to": "done",
                "action": "small_ok",
                "guard_kind": "amount_at_most",
                "guard_value": "10000",
            },
            {
                "from": "open",
                "to": "escalated",
                "action": "big",
                "guard_kind": "amount_at_least",
                "guard_value": "10001",
            },
            {
                "from": "open",
                "to": "done",
                "action": "regional",
                "guard_kind": "field_equals",
                "guard_value": "region=north",
            },
            {
                "from": "open",
                "to": "done",
                "action": "boss_ok",
                "guard_kind": "role",
                "guard_value": "supervisor",
            },
            {"from": "escalated", "to": "done", "action": "close", "required_role": "supervisor"},
        ],
    }
    workflows.define_workflow(db, ACTOR, spec)
    workflows.activate_definition(db, ACTOR, "guarded")


def test_amount_guards_fail_closed(db: Database) -> None:
    _guarded_definition(db)
    instances.start_instance(db, ACTOR, "WI-1", "guarded", "GEN-1", context={"amount_cents": 20000})
    with pytest.raises(StateError, match="exceeds"):
        instances.transition(db, ACTOR, "WI-1", "small_ok")
    moved = instances.transition(db, ACTOR, "WI-1", "big")
    assert moved["current_state"] == "escalated"
    instances.start_instance(db, ACTOR, "WI-2", "guarded", "GEN-2")
    with pytest.raises(StateError, match="needs amount_cents"):
        instances.transition(db, ACTOR, "WI-2", "small_ok")
    with pytest.raises(StateError, match="needs amount_cents"):
        instances.transition(db, ACTOR, "WI-2", "big")
    # A context patch at transition time can supply the amount.
    done = instances.transition(db, ACTOR, "WI-2", "small_ok", context_patch={"amount_cents": 5})
    assert done["context"]["amount_cents"] == 5


def test_field_and_role_guards(db: Database) -> None:
    _guarded_definition(db)
    add_staff(db, ACTOR, "pat", "Pat", "supervisor")
    instances.start_instance(db, ACTOR, "WI-1", "guarded", "GEN-1", context={"region": "south"})
    with pytest.raises(StateError, match="region is not 'north'"):
        instances.transition(db, ACTOR, "WI-1", "regional")
    with pytest.raises(StateError, match="needs role supervisor"):
        instances.transition(db, ACTOR, "WI-1", "boss_ok")
    # Staff record supplies pat's role; context can assert it too.
    done = instances.transition(db, "pat", "WI-1", "boss_ok")
    assert done["status"] == "completed"
    instances.start_instance(db, ACTOR, "WI-2", "guarded", "GEN-2", context={"amount_cents": 99999})
    instances.transition(db, ACTOR, "WI-2", "big")
    with pytest.raises(StateError, match="needs role supervisor"):
        instances.transition(db, ACTOR, "WI-2", "close")
    closed = instances.transition(
        db, "jo", "WI-2", "close", context_patch={"actor_role": "supervisor"}
    )
    assert closed["status"] == "completed"


def test_queues_by_entity_and_state(seeded: Database) -> None:
    instances.start_instance(seeded, ACTOR, "WI-1", "general", "GEN-1")
    instances.start_instance(seeded, ACTOR, "WI-2", "general", "GEN-2")
    instances.transition(seeded, ACTOR, "WI-2", "begin_review")
    assert [r["code"] for r in instances.open_instances_for_entity(seeded, "general", "GEN-1")] == [
        "WI-1"
    ]
    assert [r["code"] for r in instances.open_instances_in_state(seeded, "submitted")] == ["WI-1"]
    assert [r["code"] for r in instances.open_instances_in_state(seeded, "in_review")] == ["WI-2"]
    listed = instances.list_instances(seeded, status="active", entity_kind="general")
    assert [r["code"] for r in listed] == ["WI-1", "WI-2"]
    with pytest.raises(ValidationError, match="status"):
        instances.list_instances(seeded, status="pending")
