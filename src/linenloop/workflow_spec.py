"""Workflow definition spec parsing and reachability."""

from __future__ import annotations

import re
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.staff import STAFF_ROLES

GUARD_KINDS = ("none", "amount_at_most", "amount_at_least", "role", "not_starter", "field_equals")
_STATE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _state_key(value: object, field: str) -> str:
    key = str(value or "").strip().lower()
    if not _STATE_KEY_RE.match(key):
        raise ValidationError(f"{field} must be a lowercase state key: {value!r}")
    return key


def parse_spec(spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Validate a definition spec dict; return cleaned states/transitions."""
    raw_states = spec.get("states")
    raw_transitions = spec.get("transitions")
    if not isinstance(raw_states, list) or not raw_states:
        raise ValidationError("workflow spec needs a non-empty 'states' list")
    if not isinstance(raw_transitions, list) or not raw_transitions:
        raise ValidationError("workflow spec needs a non-empty 'transitions' list")
    states: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_states):
        if not isinstance(raw, dict):
            raise ValidationError(f"states[{index}] must be an object")
        key = _state_key(raw.get("key"), f"states[{index}].key")
        if key in seen:
            raise ValidationError(f"duplicate state key: {key}")
        seen.add(key)
        states.append(
            {
                "key": key,
                "label": v.optional_text(str(raw.get("label") or key), "state label", 120),
                "is_initial": 1 if raw.get("initial") else 0,
                "is_terminal": 1 if raw.get("terminal") else 0,
                "sort": index,
            }
        )
    initials = [state["key"] for state in states if state["is_initial"]]
    if len(initials) != 1:
        raise ValidationError(f"workflow needs exactly one initial state, found {len(initials)}")
    terminals = {state["key"] for state in states if state["is_terminal"]}
    if not terminals:
        raise ValidationError("workflow needs at least one terminal state")
    if initials[0] in terminals:
        raise ValidationError("the initial state cannot also be terminal")
    transitions: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for index, raw in enumerate(raw_transitions):
        if not isinstance(raw, dict):
            raise ValidationError(f"transitions[{index}] must be an object")
        from_state = _state_key(raw.get("from"), f"transitions[{index}].from")
        to_state = _state_key(raw.get("to"), f"transitions[{index}].to")
        for key in (from_state, to_state):
            if key not in seen:
                raise ValidationError(f"transition names unknown state: {key}")
        if from_state in terminals:
            raise ValidationError(f"terminal state {from_state} cannot have outgoing transitions")
        action = str(raw.get("action") or "").strip().lower()
        if not _ACTION_RE.match(action):
            raise ValidationError(f"transitions[{index}].action is not an action name: {action!r}")
        if (from_state, action) in seen_pairs:
            raise ValidationError(f"duplicate transition {action} from {from_state}")
        seen_pairs.add((from_state, action))
        guard_kind = v.require_choice(
            str(raw.get("guard_kind") or "none"), GUARD_KINDS, "guard kind"
        )
        guard_value = v.optional_text(str(raw.get("guard_value") or ""), "guard value", 200)
        if guard_kind in ("amount_at_most", "amount_at_least"):
            if not guard_value.isdigit():
                raise ValidationError(
                    f"{guard_kind} guard value must be an amount in cents: {guard_value!r}"
                )
        elif guard_kind == "role":
            guard_value = v.require_choice(guard_value, STAFF_ROLES, "guard role")
        elif guard_kind == "field_equals":
            field, sep, _ = guard_value.partition("=")
            if not sep or not field.strip():
                raise ValidationError(
                    f"field_equals guard value must look like field=value: {guard_value!r}"
                )
        elif guard_value:
            raise ValidationError(f"{guard_kind} guard takes no guard value")
        required_role = str(raw.get("required_role") or "").strip().lower()
        if required_role:
            required_role = v.require_choice(required_role, STAFF_ROLES, "required role")
        transitions.append(
            {
                "from_state": from_state,
                "to_state": to_state,
                "action": action,
                "guard_kind": guard_kind,
                "guard_value": guard_value,
                "required_role": required_role,
            }
        )
    # A definition whose initial state cannot reach any terminal would
    # strand every instance; that is refused, not merely reported.
    reachable_states = reachable(initials[0], transitions)
    if not reachable_states & terminals:
        raise ValidationError("no terminal state is reachable from the initial state")
    return states, transitions


def reachable(start: str, transitions: list[dict[str, Any]]) -> set[str]:
    edges: dict[str, list[str]] = {}
    for transition in transitions:
        edges.setdefault(str(transition["from_state"]), []).append(str(transition["to_state"]))
    seen: set[str] = set()
    stack = [start]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(edges.get(node, []))
    return seen
