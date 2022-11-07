"""Workflow definition validation, versioning and graph reports."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import ACTOR
from linenloop import workflows
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError


def spec(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "code": "purchase_approval",
        "name": "Purchase approval",
        "entity_kind": "purchase",
        "states": [
            {"key": "submitted", "initial": True},
            {"key": "in_review"},
            {"key": "approved", "terminal": True},
            {"key": "rejected", "terminal": True},
        ],
        "transitions": [
            {"from": "submitted", "to": "in_review", "action": "begin_review"},
            {
                "from": "in_review",
                "to": "approved",
                "action": "approve",
                "guard_kind": "not_starter",
            },
            {"from": "in_review", "to": "rejected", "action": "reject"},
            {"from": "in_review", "to": "submitted", "action": "request_changes"},
        ],
    }
    base.update(overrides)
    return base


def test_define_and_get_round_trip(db: Database) -> None:
    created = workflows.define_workflow(db, ACTOR, spec())
    assert created["version"] == 1
    assert created["status"] == "draft"
    assert [s["state_key"] for s in created["states"]] == [
        "submitted",
        "in_review",
        "approved",
        "rejected",
    ]
    assert created["states"][0]["is_initial"] == 1
    approve = next(t for t in created["transitions"] if t["action"] == "approve")
    assert approve["guard_kind"] == "not_starter"
    fetched = workflows.get_definition(db, "purchase_approval")
    assert fetched["id"] == created["id"]


def test_second_define_is_next_version_and_activate_supersedes(db: Database) -> None:
    workflows.define_workflow(db, ACTOR, spec())
    workflows.activate_definition(db, ACTOR, "purchase_approval")
    second = workflows.define_workflow(db, ACTOR, spec(name="Purchase approval v2"))
    assert second["version"] == 2
    # Draft v2 does not displace active v1 for plain get/active lookups.
    assert workflows.get_definition(db, "purchase_approval")["version"] == 1
    workflows.activate_definition(db, ACTOR, "purchase_approval", 2)
    assert workflows.active_definition(db, "purchase_approval")["version"] == 2
    assert workflows.get_definition(db, "purchase_approval", 1)["status"] == "superseded"
    listed = workflows.list_definitions(db, entity_kind="purchase")
    assert [(row["version"], row["status"]) for row in listed] == [
        (2, "active"),
        (1, "superseded"),
    ]


def test_activate_twice_and_retire_rules(db: Database) -> None:
    workflows.define_workflow(db, ACTOR, spec())
    workflows.activate_definition(db, ACTOR, "purchase_approval")
    with pytest.raises(StateError, match="already active"):
        workflows.activate_definition(db, ACTOR, "purchase_approval")
    retired = workflows.retire_definition(db, ACTOR, "purchase_approval")
    assert retired["status"] == "retired"
    with pytest.raises(StateError, match="already retired"):
        workflows.retire_definition(db, ACTOR, "purchase_approval")
    with pytest.raises(StateError, match="retired"):
        workflows.activate_definition(db, ACTOR, "purchase_approval")
    with pytest.raises(StateError, match="no active version"):
        workflows.active_definition(db, "purchase_approval")


def test_unknown_definition(db: Database) -> None:
    with pytest.raises(NotFoundError, match="no such workflow"):
        workflows.get_definition(db, "missing_flow")
    with pytest.raises(ValidationError):
        workflows.get_definition(db, "bad code!")


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda s: s.update(states=[]), "non-empty 'states'"),
        (lambda s: s.update(transitions=[]), "non-empty 'transitions'"),
        (lambda s: s["states"].append({"key": "submitted"}), "duplicate state"),
        (lambda s: s["states"][1].update(initial=True), "exactly one initial"),
        (lambda s: s["states"][0].update(initial=False), "exactly one initial"),
        (lambda s: [st.update(terminal=False) for st in s["states"]], "terminal"),
        (lambda s: s["states"][0].update(terminal=True), "cannot also be terminal"),
        (
            lambda s: s["transitions"].append(
                {"from": "submitted", "to": "nowhere", "action": "jump"}
            ),
            "unknown state",
        ),
        (
            lambda s: s["transitions"].append(
                {"from": "approved", "to": "submitted", "action": "reopen"}
            ),
            "terminal state",
        ),
        (
            lambda s: s["transitions"].append(
                {"from": "in_review", "to": "rejected", "action": "approve"}
            ),
            "duplicate transition",
        ),
        (lambda s: s["transitions"][0].update(action="Begin Review"), "not an action"),
        (lambda s: s["states"][1].update(key="In Review"), "state key"),
        (lambda s: s.update(entity_kind="invoice"), "entity kind"),
        (lambda s: s.update(name="  "), "workflow name"),
    ],
)
def test_define_refuses_broken_specs(db: Database, mutate: Any, message: str) -> None:
    broken = spec()
    mutate(broken)
    with pytest.raises(ValidationError, match=message):
        workflows.define_workflow(db, ACTOR, broken)


def test_define_refuses_unreachable_terminal(db: Database) -> None:
    broken = spec(
        transitions=[
            {"from": "submitted", "to": "in_review", "action": "begin_review"},
            {"from": "in_review", "to": "submitted", "action": "request_changes"},
        ]
    )
    with pytest.raises(ValidationError, match="no terminal state is reachable"):
        workflows.define_workflow(db, ACTOR, broken)


@pytest.mark.parametrize(
    "guard, message",
    [
        ({"guard_kind": "amount_at_most", "guard_value": "lots"}, "amount in cents"),
        ({"guard_kind": "amount_at_least", "guard_value": "-5"}, "amount in cents"),
        ({"guard_kind": "role", "guard_value": "boss"}, "guard role"),
        ({"guard_kind": "field_equals", "guard_value": "region"}, "field=value"),
        ({"guard_kind": "none", "guard_value": "extra"}, "takes no guard value"),
        ({"guard_kind": "not_starter", "guard_value": "extra"}, "takes no guard value"),
        ({"guard_kind": "sometimes"}, "guard kind"),
        ({"required_role": "boss"}, "required role"),
    ],
)
def test_define_validates_guards(db: Database, guard: dict[str, str], message: str) -> None:
    broken = spec()
    broken["transitions"][1] = {"from": "in_review", "to": "approved", "action": "approve", **guard}
    with pytest.raises(ValidationError, match=message):
        workflows.define_workflow(db, ACTOR, broken)


def test_validate_reports_unreachable_dead_ends_and_cycles(db: Database) -> None:
    graph = spec()
    graph["states"] += [{"key": "archived"}, {"key": "limbo"}]
    graph["transitions"].append({"from": "submitted", "to": "limbo", "action": "park"})
    workflows.define_workflow(db, ACTOR, graph)
    report = workflows.validate_definition(db, "purchase_approval")
    assert report["valid"] is False
    assert report["unreachable_states"] == ["archived"]
    assert report["dead_ends"] == ["archived", "limbo"]
    assert report["cannot_reach_terminal"] == ["archived", "limbo"]
    assert report["cycle_states"] == ["in_review", "submitted"]
    assert report["initial_state"] == "submitted"
    assert report["terminal_states"] == ["approved", "rejected"]
    # Dead ends block activation even though define allowed the draft.
    with pytest.raises(ConflictError, match="dead ends"):
        workflows.activate_definition(db, ACTOR, "purchase_approval")


def test_validate_clean_graph_with_cycle_is_valid(db: Database) -> None:
    workflows.define_workflow(db, ACTOR, spec())
    report = workflows.validate_definition(db, "purchase_approval")
    assert report["valid"] is True
    assert report["unreachable_states"] == []
    assert report["dead_ends"] == []
    assert report["cycle_states"] == ["in_review", "submitted"]
    assert report["states"] == 4
    assert report["transitions"] == 4


def test_seed_is_idempotent_and_preserves_operator_versions(db: Database) -> None:
    from linenloop import workflow_seed

    first = workflow_seed.seed_workflows(db, ACTOR)
    assert first["definitions_created"] == [
        "purchase_approval",
        "credit_approval",
        "contract_approval",
        "general",
    ]
    assert len(first["policies"]["created"]) == 8
    assert len(first["sod_rules"]["created"]) == 4
    second = workflow_seed.seed_workflows(db, ACTOR)
    assert second["definitions_created"] == []
    assert len(second["definitions_skipped"]) == 4
    for code in first["definitions_created"]:
        assert workflows.active_definition(db, code)["version"] == 1
        assert workflows.validate_definition(db, code)["valid"] is True


def test_health_checks_pass_on_seeded_database(db: Database) -> None:
    from linenloop import health_workflow, workflow_seed

    workflow_seed.seed_workflows(db, ACTOR)
    tables = {
        str(row["name"]) for row in db.query("SELECT name FROM sqlite_master WHERE type = 'table'")
    }
    checks = health_workflow.workflow_checks(db, tables)
    assert len(checks) == 11
    assert all(check["status"] == "ok" for check in checks)
    # Without the workflow tables present, checks stay silent.
    assert health_workflow.workflow_checks(db, set()) == []


def test_export_spec_columns_match_schema(db: Database) -> None:
    from linenloop import export_spec_workflow

    assert len(export_spec_workflow.TABLES) == 12
    for table, columns in export_spec_workflow.TABLES.items():
        actual = tuple(str(row["name"]) for row in db.query(f"PRAGMA table_info({table})"))
        assert actual == columns, table
    # Parents precede children for restore order.
    order = list(export_spec_workflow.TABLES)
    assert order.index("workflow_definitions") < order.index("workflow_instances")
    assert order.index("approval_requests") < order.index("approval_decisions")
