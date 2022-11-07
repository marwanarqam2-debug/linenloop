"""Standard workflow definitions, policies and SoD rules, seeded once.

The four approval graphs share a shape -- submitted, in review, then
approved / rejected / withdrawn, with a rework loop back to submitted
-- and differ where the business differs: purchase approval is
guarded by ``not_starter`` (the order's creator cannot approve it),
credit approval needs a supervisor for the final step, and contract
approval routes through a commercial review state. Seeding is
idempotent by code: a definition that already exists (any version)
is left alone, so operator edits survive a re-seed.
"""

from __future__ import annotations

from typing import Any

from linenloop import approval_policy, sod
from linenloop.db import Database, mutation
from linenloop.workflows import activate_definition, define_workflow

_APPROVAL_STATES: list[dict[str, Any]] = [
    {"key": "submitted", "label": "Submitted", "initial": True},
    {"key": "in_review", "label": "In review"},
    {"key": "approved", "label": "Approved", "terminal": True},
    {"key": "rejected", "label": "Rejected", "terminal": True},
    {"key": "withdrawn", "label": "Withdrawn", "terminal": True},
]


def _approval_transitions(approve_guard: dict[str, str]) -> list[dict[str, Any]]:
    return [
        {"from": "submitted", "to": "in_review", "action": "begin_review"},
        {"from": "submitted", "to": "withdrawn", "action": "withdraw"},
        {"from": "in_review", "to": "approved", "action": "approve", **approve_guard},
        {"from": "in_review", "to": "rejected", "action": "reject"},
        {"from": "in_review", "to": "submitted", "action": "request_changes"},
        {"from": "in_review", "to": "withdrawn", "action": "withdraw"},
    ]


STANDARD_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "code": "purchase_approval",
        "name": "Purchase order approval",
        "entity_kind": "purchase",
        "states": _APPROVAL_STATES,
        "transitions": _approval_transitions({"guard_kind": "not_starter"}),
    },
    {
        "code": "credit_approval",
        "name": "Credit limit approval",
        "entity_kind": "credit",
        "states": _APPROVAL_STATES,
        "transitions": _approval_transitions({"required_role": "supervisor"}),
    },
    {
        "code": "contract_approval",
        "name": "Contract renewal approval",
        "entity_kind": "contract",
        "states": [
            {"key": "submitted", "label": "Submitted", "initial": True},
            {"key": "commercial_review", "label": "Commercial review"},
            {"key": "in_review", "label": "In review"},
            {"key": "approved", "label": "Approved", "terminal": True},
            {"key": "rejected", "label": "Rejected", "terminal": True},
            {"key": "withdrawn", "label": "Withdrawn", "terminal": True},
        ],
        "transitions": [
            {"from": "submitted", "to": "commercial_review", "action": "begin_review"},
            {"from": "submitted", "to": "withdrawn", "action": "withdraw"},
            {
                "from": "commercial_review",
                "to": "in_review",
                "action": "commercial_ok",
                "required_role": "office",
            },
            {"from": "commercial_review", "to": "rejected", "action": "reject"},
            {"from": "commercial_review", "to": "submitted", "action": "request_changes"},
            {
                "from": "in_review",
                "to": "approved",
                "action": "approve",
                "required_role": "supervisor",
            },
            {"from": "in_review", "to": "rejected", "action": "reject"},
            {"from": "in_review", "to": "submitted", "action": "request_changes"},
            {"from": "in_review", "to": "withdrawn", "action": "withdraw"},
        ],
    },
    {
        "code": "general",
        "name": "General approval",
        "entity_kind": "general",
        "states": _APPROVAL_STATES,
        "transitions": _approval_transitions({}),
    },
)


@mutation
def seed_workflows(db: Database, actor: str) -> dict[str, Any]:
    """Seed standard definitions (activated), policies and SoD rules."""
    definitions_created: list[str] = []
    definitions_skipped: list[str] = []
    for spec in STANDARD_DEFINITIONS:
        existing = db.query_one(
            "SELECT code FROM workflow_definitions WHERE code = ?", (spec["code"],)
        )
        if existing:
            definitions_skipped.append(str(spec["code"]))
            continue
        define_workflow(db, actor, spec)
        activate_definition(db, actor, str(spec["code"]))
        definitions_created.append(str(spec["code"]))
    policies = approval_policy.seed_default_policies(db, actor)
    rules = sod.seed_default_sod_rules(db, actor)
    return {
        "definitions_created": definitions_created,
        "definitions_skipped": definitions_skipped,
        "policies": policies,
        "sod_rules": rules,
    }
