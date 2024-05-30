"""Workflow command groups: workflow, delegation, policy."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from linenloop import approval_policy, delegation, workflow_instances, workflow_seed, workflows
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database
from linenloop.errors import ValidationError

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT, PERIOD = c.LIMIT_ARG, c.PERIOD_ARGS


def _context_arg(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    try:
        loaded = json.loads(text)
    except json.JSONDecodeError:
        raise ValidationError(f"--context must be a JSON object: {text!r}") from None
    if not isinstance(loaded, dict):
        raise ValidationError("--context must be a JSON object")
    return loaded


# -- workflow -------------------------------------------------------------


_wf_seed = c.call_handler(workflow_seed.seed_workflows, actor=True)


def _wf_define(db: Database, a: Args) -> Result:
    try:
        spec = json.loads(a.spec)
    except json.JSONDecodeError:
        raise ValidationError("--spec must be a JSON object") from None
    if not isinstance(spec, dict):
        raise ValidationError("--spec must be a JSON object")
    return workflows.define_workflow(db, c.actor_from(a), spec), 0


_wf_list = c.call_handler(workflows.list_definitions, "entity_kind", "status", "limit")


def _wf_show(db: Database, a: Args) -> Result:
    return workflows.get_definition(db, a.code, a.version or None), 0


def _wf_validate(db: Database, a: Args) -> Result:
    report = workflows.validate_definition(db, a.code, a.version or None)
    return report, 0 if report["valid"] else 1


def _wf_activate(db: Database, a: Args) -> Result:
    return workflows.activate_definition(db, c.actor_from(a), a.code, a.version or None), 0


def _wf_retire(db: Database, a: Args) -> Result:
    return workflows.retire_definition(db, c.actor_from(a), a.code, a.version or None), 0


def _wf_start(db: Database, a: Args) -> Result:
    return workflow_instances.start_instance(
        db,
        c.actor_from(a),
        a.code,
        a.definition,
        a.entity,
        context=_context_arg(a.context),
        priority=a.priority,
        due_at=a.due_at,
        sla_hours=a.sla_hours or None,
    ), 0


def _wf_transition(db: Database, a: Args) -> Result:
    return workflow_instances.transition(
        db,
        c.actor_from(a),
        a.code,
        a.action,
        note=a.note,
        at=a.at,
        context_patch=_context_arg(a.context),
    ), 0


_wf_cancel = c.call_handler(workflow_instances.cancel_instance, "code", "reason", actor=True)


_wf_history = c.call_handler(workflow_instances.instance_history, "code")


_wf_actions = c.call_handler(workflow_instances.available_actions, "code")


def _wf_instances(db: Database, a: Args) -> Result:
    if a.entity_kind and a.entity:
        return workflow_instances.open_instances_for_entity(db, a.entity_kind, a.entity), 0
    if a.state:
        return workflow_instances.open_instances_in_state(db, a.state, a.limit), 0
    return workflow_instances.list_instances(db, a.status, a.entity_kind, None, a.limit), 0


def _register_workflow(groups: SubParsers) -> None:
    g = c.add_group(groups, "workflow", "workflow definitions and running instances")
    c.register_table(
        g,
        {
            "seed": ("seed standard definitions, policies and SoD rules", _wf_seed, ()),
            "define": ("define a workflow from a JSON spec", _wf_define, (req("--spec"),)),
            "show": (
                "show a definition with states and transitions",
                _wf_show,
                ("code", int_arg("--version", 0)),
            ),
            "validate": (
                "graph report (exit 1 when invalid)",
                _wf_validate,
                ("code", int_arg("--version", 0)),
            ),
            "activate": (
                "activate a definition version",
                _wf_activate,
                ("code", int_arg("--version", 0)),
            ),
            "retire": (
                "retire a definition version",
                _wf_retire,
                ("code", int_arg("--version", 0)),
            ),
            "start": (
                "start an instance for an entity",
                _wf_start,
                (
                    req("--code"),
                    req("--definition"),
                    req("--entity"),
                    "--context",
                    dft("--priority", "normal"),
                    "--due-at",
                    int_arg("--sla-hours", 0),
                ),
            ),
            "transition": (
                "take a guarded transition",
                _wf_transition,
                ("code", req("--action"), dft("--note", ""), "--at", "--context"),
            ),
            "cancel": ("cancel an active instance", _wf_cancel, ("code", dft("--reason", ""))),
            "history": ("instance event history", _wf_history, ("code",)),
            "actions": ("transitions available from the current state", _wf_actions, ("code",)),
            "instances": (
                "list instances (filter by status, entity or state)",
                _wf_instances,
                ("--status", "--entity-kind", "--entity", "--state", LIMIT),
            ),
        },
    )
    c.list_leaf(g, "list workflow definitions", _wf_list, "--entity-kind", "--status")


# -- delegation -----------------------------------------------------------


_del_create = c.call_handler(
    delegation.create_delegation,
    "code",
    "delegator",
    "delegate",
    "starts_on",
    "ends_on",
    actor=True,
    kw={"scope": "scope", "max_amount_cents": "max_amount_cents", "reason": "reason"},
)


_del_list = c.call_handler(delegation.list_delegations, "person", "status", "limit")


_del_revoke = c.call_handler(delegation.revoke_delegation, "code", "reason", actor=True)


_del_active = c.call_handler(delegation.active_delegates, "person", "on")


_del_held = c.call_handler(delegation.delegations_held, "person", "on")


_del_can_act = c.call_handler(
    delegation.can_act_for,
    "actor_person",
    "for_person",
    "kind",
    "amount_cents",
    "on",
    negative_unless_key="allowed",
)


def _del_expiring(db: Database, a: Args) -> Result:
    rows = delegation.expiring_delegations(db, a.as_of, a.within_days)
    return rows, 1 if rows else 0


def _register_delegation(groups: SubParsers) -> None:
    g = c.add_group(groups, "delegation", "bounded authority to act for someone else")
    c.register_table(
        g,
        {
            "create": (
                "delegate approval authority",
                _del_create,
                (
                    req("--code"),
                    req("--delegator"),
                    req("--delegate"),
                    req("--starts-on"),
                    req("--ends-on"),
                    dft("--scope", "all"),
                    int_arg("--max-amount-cents", 0),
                    dft("--reason", ""),
                ),
            ),
            "revoke": ("revoke a delegation", _del_revoke, ("code", dft("--reason", ""))),
            "active": (
                "who may act for a person on a date",
                _del_active,
                (req("--person"), req("--on")),
            ),
            "held": (
                "delegations a person holds on a date",
                _del_held,
                (req("--person"), req("--on")),
            ),
            "can-act": (
                "may actor decide for a person (exit 1 when not)",
                _del_can_act,
                (
                    req("--actor-person"),
                    req("--for-person"),
                    req("--kind"),
                    int_arg("--amount-cents", 0),
                    req("--on"),
                ),
            ),
            "expiring": (
                "delegations ending soon (exit 1 when any)",
                _del_expiring,
                (req("--as-of"), int_arg("--within-days", 14)),
            ),
        },
    )
    c.list_leaf(g, "list delegations", _del_list, "--person", "--status")


# -- policy ---------------------------------------------------------------


def _pol_create(db: Database, a: Args) -> Result:
    return approval_policy.create_policy(
        db,
        c.actor_from(a),
        a.code,
        a.kind,
        a.min_amount_cents,
        a.max_amount_cents if a.max_amount_cents >= 0 else None,
        required_approvals=a.required_approvals,
        required_role=a.required_role,
        sla_hours=a.sla_hours,
    ), 0


_pol_list = c.call_handler(approval_policy.list_policies, "kind", "status", "limit")


_pol_retire = c.call_handler(approval_policy.retire_policy, "code", actor=True)


_pol_explain = c.call_handler(
    approval_policy.explain_policy, "kind", "amount_cents", negative_unless_key="matched"
)


_pol_seed = c.call_handler(approval_policy.seed_default_policies, actor=True)


def _register_policy(groups: SubParsers) -> None:
    g = c.add_group(groups, "policy", "approval amount bands, quorum and SLA")
    c.register_table(
        g,
        {
            "create": (
                "create an approval policy band",
                _pol_create,
                (
                    req("--code"),
                    req("--kind"),
                    int_arg("--min-amount-cents", 0),
                    int_arg("--max-amount-cents", -1),
                    int_arg("--required-approvals", 1),
                    dft("--required-role", ""),
                    int_arg("--sla-hours", 48),
                ),
            ),
            "retire": ("retire a policy", _pol_retire, ("code",)),
            "explain": (
                "which policy an amount would get (exit 1 when none)",
                _pol_explain,
                (req("--kind"), int_arg("--amount-cents")),
            ),
            "seed": ("seed the default policy bands", _pol_seed, ()),
        },
    )
    c.list_leaf(g, "list approval policies", _pol_list, "--kind", "--status")


def register(groups: SubParsers) -> None:
    _register_workflow(groups)
    _register_delegation(groups)
    _register_policy(groups)
