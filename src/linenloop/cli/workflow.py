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


def _wf_seed(db: Database, a: Args) -> Result:
    return workflow_seed.seed_workflows(db, c.actor_from(a)), 0


def _wf_define(db: Database, a: Args) -> Result:
    try:
        spec = json.loads(a.spec)
    except json.JSONDecodeError:
        raise ValidationError("--spec must be a JSON object") from None
    if not isinstance(spec, dict):
        raise ValidationError("--spec must be a JSON object")
    return workflows.define_workflow(db, c.actor_from(a), spec), 0


def _wf_list(db: Database, a: Args) -> Result:
    return workflows.list_definitions(db, a.entity_kind, a.status, a.limit), 0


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


def _wf_cancel(db: Database, a: Args) -> Result:
    return workflow_instances.cancel_instance(db, c.actor_from(a), a.code, a.reason), 0


def _wf_history(db: Database, a: Args) -> Result:
    return workflow_instances.instance_history(db, a.code), 0


def _wf_actions(db: Database, a: Args) -> Result:
    return workflow_instances.available_actions(db, a.code), 0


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


def _del_create(db: Database, a: Args) -> Result:
    return delegation.create_delegation(
        db,
        c.actor_from(a),
        a.code,
        a.delegator,
        a.delegate,
        a.starts_on,
        a.ends_on,
        scope=a.scope,
        max_amount_cents=a.max_amount_cents,
        reason=a.reason,
    ), 0


def _del_list(db: Database, a: Args) -> Result:
    return delegation.list_delegations(db, a.person, a.status, a.limit), 0


def _del_revoke(db: Database, a: Args) -> Result:
    return delegation.revoke_delegation(db, c.actor_from(a), a.code, a.reason), 0


def _del_active(db: Database, a: Args) -> Result:
    return delegation.active_delegates(db, a.person, a.on), 0


def _del_held(db: Database, a: Args) -> Result:
    return delegation.delegations_held(db, a.person, a.on), 0


def _del_can_act(db: Database, a: Args) -> Result:
    result = delegation.can_act_for(db, a.actor_person, a.for_person, a.kind, a.amount_cents, a.on)
    return result, 0 if result["allowed"] else 1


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


def _pol_list(db: Database, a: Args) -> Result:
    return approval_policy.list_policies(db, a.kind, a.status, a.limit), 0


def _pol_retire(db: Database, a: Args) -> Result:
    return approval_policy.retire_policy(db, c.actor_from(a), a.code), 0


def _pol_explain(db: Database, a: Args) -> Result:
    result = approval_policy.explain_policy(db, a.kind, a.amount_cents)
    return result, 0 if result["matched"] else 1


def _pol_seed(db: Database, a: Args) -> Result:
    return approval_policy.seed_default_policies(db, c.actor_from(a)), 0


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
