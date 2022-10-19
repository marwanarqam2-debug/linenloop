"""Doctor checks for workflow definitions, approvals and delegation.

These are the invariants the domain modules enforce on write, restated
as counts so a restored or hand-edited database that broke them is
reported rather than trusted: exactly one initial state per definition,
instances sitting in states their definition knows, decided requests
carrying a decision time, quorum never exceeded by approvals, and no
delegation pointing at its own delegator.
"""

from __future__ import annotations

from typing import Any

from linenloop.db import Database
from linenloop.health_common import count_check


def workflow_checks(db: Database, table_set: set[str]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    if "workflow_definitions" in table_set:
        count_check(
            db,
            checks,
            "workflow_initial_states",
            "SELECT COUNT(*) AS n FROM workflow_definitions d WHERE"
            " (SELECT COUNT(*) FROM workflow_states s"
            "  WHERE s.definition_id = d.id AND s.is_initial = 1) <> 1",
            "every workflow definition has exactly one initial state",
            "{n} workflow definition(s) without exactly one initial state",
        )
        count_check(
            db,
            checks,
            "workflow_transition_states",
            "SELECT COUNT(*) AS n FROM workflow_transitions t WHERE"
            " NOT EXISTS (SELECT 1 FROM workflow_states s"
            "  WHERE s.definition_id = t.definition_id AND s.state_key = t.from_state)"
            " OR NOT EXISTS (SELECT 1 FROM workflow_states s"
            "  WHERE s.definition_id = t.definition_id AND s.state_key = t.to_state)",
            "workflow transitions name known states",
            "{n} workflow transition(s) naming unknown states",
        )
        count_check(
            db,
            checks,
            "workflow_active_versions",
            "SELECT COUNT(*) AS n FROM (SELECT code FROM workflow_definitions"
            " WHERE status = 'active' GROUP BY code HAVING COUNT(*) > 1)",
            "at most one active version per workflow code",
            "{n} workflow code(s) with several active versions",
        )
    if "workflow_instances" in table_set:
        count_check(
            db,
            checks,
            "workflow_instance_states",
            "SELECT COUNT(*) AS n FROM workflow_instances i WHERE NOT EXISTS"
            " (SELECT 1 FROM workflow_states s WHERE s.definition_id = i.definition_id"
            "  AND s.state_key = i.current_state)",
            "instances sit in a state their definition knows",
            "{n} workflow instance(s) in an unknown state",
        )
        count_check(
            db,
            checks,
            "workflow_instance_status",
            "SELECT COUNT(*) AS n FROM workflow_instances i"
            " JOIN workflow_states s ON s.definition_id = i.definition_id"
            "  AND s.state_key = i.current_state"
            " WHERE (s.is_terminal = 1 AND i.status = 'active')"
            " OR (s.is_terminal = 0 AND i.status = 'completed')",
            "instance status agrees with terminal states",
            "{n} workflow instance(s) whose status disagrees with its state",
        )
    if "approval_requests" in table_set:
        count_check(
            db,
            checks,
            "approval_decided_times",
            "SELECT COUNT(*) AS n FROM approval_requests"
            " WHERE (status IN ('approved', 'rejected') AND decided_at IS NULL)"
            " OR required_approvals < 1 OR amount_cents < 0",
            "decided approval requests carry a decision time and sane quorum",
            "{n} approval request(s) with missing decision time or bad quorum",
        )
        count_check(
            db,
            checks,
            "approval_quorum",
            "SELECT COUNT(*) AS n FROM approval_requests r WHERE r.status = 'approved'"
            " AND (SELECT COUNT(*) FROM approval_decisions d"
            "  WHERE d.request_id = r.id AND d.decision = 'approve')"
            " < r.required_approvals",
            "approved requests met their quorum",
            "{n} approved request(s) short of quorum",
        )
        count_check(
            db,
            checks,
            "approval_policy_bands",
            "SELECT COUNT(*) AS n FROM approval_policies"
            " WHERE min_amount_cents < 0 OR required_approvals < 1 OR sla_hours < 1"
            " OR (max_amount_cents IS NOT NULL AND max_amount_cents < min_amount_cents)",
            "approval policy bands are in range",
            "{n} approval polic(ies) with out-of-range bands",
        )
    if "delegations" in table_set:
        count_check(
            db,
            checks,
            "delegation_sanity",
            "SELECT COUNT(*) AS n FROM delegations"
            " WHERE delegator = delegate OR ends_on < starts_on OR max_amount_cents < 0",
            "delegations name two people and a forward window",
            "{n} delegation(s) self-pointing or reversed",
        )
        count_check(
            db,
            checks,
            "sod_rule_pairs",
            "SELECT COUNT(*) AS n FROM sod_rules WHERE action_a = action_b"
            " OR severity NOT IN ('block', 'warn')",
            "SoD rules pair two different actions",
            "{n} SoD rule(s) pairing an action with itself",
        )
    if "sla_escalations" in table_set:
        count_check(
            db,
            checks,
            "escalation_acknowledgements",
            "SELECT COUNT(*) AS n FROM sla_escalations"
            " WHERE (acknowledged_by = '') <> (acknowledged_at IS NULL)",
            "escalation acknowledgements name who and when together",
            "{n} escalation(s) half-acknowledged",
        )
    return checks
