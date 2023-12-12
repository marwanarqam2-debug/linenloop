"""Workflow and approval tables. Composed into the snapshot spec.

Parents come before children so a restore inserting in spec order never
points a foreign key at a row that does not exist yet: definitions
before states, transitions and instances; requests before decisions.
``app_settings`` has no surrogate id; its key is the identity.
"""

from __future__ import annotations

from linenloop.records import column_tuple

TABLES: dict[str, tuple[str, ...]] = {
    "workflow_definitions": column_tuple(
        "id code name entity_kind version status created_by created_at"
    ),
    "workflow_states": column_tuple("id definition_id state_key label is_initial is_terminal sort"),
    "workflow_transitions": column_tuple(
        "id definition_id from_state to_state action guard_kind guard_value required_role "
    ),
    "workflow_instances": column_tuple(
        "id code definition_id entity_kind entity_code current_state status started_by "
        "started_at due_at priority context created_at "
    ),
    "workflow_events": column_tuple(
        "id instance_id action from_state to_state actor note created_at"
    ),
    "approval_policies": column_tuple(
        "id code kind min_amount_cents max_amount_cents required_approvals "
        "required_role sla_hours status created_at "
    ),
    "approval_requests": column_tuple(
        "id code kind entity_code requested_by amount_cents reason status "
        "required_approvals required_role sla_hours policy_code instance_code "
        "requested_at decided_at expires_on applied apply_detail created_at "
    ),
    "approval_decisions": column_tuple(
        "id request_id approver decision note on_behalf_of decided_at"
    ),
    "delegations": column_tuple(
        "id code delegator delegate scope starts_on ends_on max_amount_cents status "
        "reason created_at "
    ),
    "sod_rules": column_tuple("id code kind action_a action_b severity status created_at"),
    "app_settings": column_tuple("key value updated_by updated_at"),
    "sla_escalations": column_tuple(
        "id ref_kind ref_code level escalated_to at acknowledged_by acknowledged_at"
    ),
}
