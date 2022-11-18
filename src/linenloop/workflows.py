"""Workflow definitions: versioned state machines as data.

A definition is a named graph of states and guarded transitions for one
entity kind (a purchase order, a credit assessment, ...). Definitions
are versioned by code: defining the same code again creates the next
version as a draft, and activating it supersedes the version that was
active. Instances pin the definition row they started under, so a new
version never rewrites a running approval.

Definition-time validation refuses graphs that cannot work at all --
not exactly one initial state, transitions naming unknown states,
duplicate (from, action) pairs, outgoing edges from a terminal state,
or no terminal reachable from the initial state. Softer problems
(unreachable states, non-terminal dead ends, cycles) are reported by
:func:`validate_definition` instead of refused, because a cycle is
often a legitimate "send it back for rework" loop and an unreachable
state may be staged for the next version.
"""

from __future__ import annotations

import re
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, NotFoundError, StateError, ValidationError
from linenloop.staff import STAFF_ROLES

ENTITY_KINDS = ("purchase", "credit", "contract", "general")
DEFINITION_STATUSES = ("draft", "active", "superseded", "retired")
GUARD_KINDS = ("none", "amount_at_most", "amount_at_least", "role", "not_starter", "field_equals")
_STATE_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _state_key(value: object, field: str) -> str:
    key = str(value or "").strip().lower()
    if not _STATE_KEY_RE.match(key):
        raise ValidationError(f"{field} must be a lowercase state key: {value!r}")
    return key


def _parse_spec(spec: dict[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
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
    reachable = _reachable(initials[0], transitions)
    if not reachable & terminals:
        raise ValidationError("no terminal state is reachable from the initial state")
    return states, transitions


def _reachable(start: str, transitions: list[dict[str, Any]]) -> set[str]:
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


def _definition_row(db: Database, definition_id: int) -> Row:
    row = db.query_one("SELECT * FROM workflow_definitions WHERE id = ?", (definition_id,))
    if row is None:  # pragma: no cover - ids come from rows just read
        raise NotFoundError(f"no such workflow definition id: {definition_id}")
    return row


def definition_states(db: Database, definition_id: int) -> list[Row]:
    return db.query(
        "SELECT state_key, label, is_initial, is_terminal, sort FROM workflow_states"
        " WHERE definition_id = ? ORDER BY sort, state_key",
        (definition_id,),
    )


def definition_transitions(db: Database, definition_id: int) -> list[Row]:
    return db.query(
        "SELECT from_state, to_state, action, guard_kind, guard_value, required_role"
        " FROM workflow_transitions WHERE definition_id = ?"
        " ORDER BY from_state, action",
        (definition_id,),
    )


def _with_graph(db: Database, row: Row) -> Row:
    return {
        **row,
        "states": definition_states(db, int(row["id"])),
        "transitions": definition_transitions(db, int(row["id"])),
    }


@mutation
def define_workflow(db: Database, actor: str, spec: dict[str, Any]) -> Row:
    """Create the next version of a definition from a spec dict (draft).

    Spec shape: ``{code, name, entity_kind, states: [{key, label?,
    initial?, terminal?}], transitions: [{from, to, action,
    guard_kind?, guard_value?, required_role?}]}``.
    """
    code = v.require_code(str(spec.get("code") or ""), "workflow code")
    name = v.require_text(str(spec.get("name") or ""), "workflow name")
    entity_kind = v.require_choice(str(spec.get("entity_kind") or ""), ENTITY_KINDS, "entity kind")
    states, transitions = _parse_spec(spec)
    row = db.query_one(
        "SELECT COALESCE(MAX(version), 0) AS top FROM workflow_definitions WHERE code = ?",
        (code,),
    )
    version = int(row["top"]) + 1 if row else 1
    cursor = db.execute(
        "INSERT INTO workflow_definitions (code, name, entity_kind, version, status,"
        " created_by, created_at) VALUES (?, ?, ?, ?, 'draft', ?, ?)",
        (code, name, entity_kind, version, actor, utc_now()),
    )
    definition_id = int(cursor.lastrowid or 0)
    for state in states:
        db.execute(
            "INSERT INTO workflow_states (definition_id, state_key, label, is_initial,"
            " is_terminal, sort) VALUES (?, ?, ?, ?, ?, ?)",
            (
                definition_id,
                state["key"],
                state["label"],
                state["is_initial"],
                state["is_terminal"],
                state["sort"],
            ),
        )
    for transition in transitions:
        db.execute(
            "INSERT INTO workflow_transitions (definition_id, from_state, to_state, action,"
            " guard_kind, guard_value, required_role) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                definition_id,
                transition["from_state"],
                transition["to_state"],
                transition["action"],
                transition["guard_kind"],
                transition["guard_value"],
                transition["required_role"],
            ),
        )
    db.audit(
        actor,
        "workflow.define",
        "workflow_definition",
        definition_id,
        {"code": code, "version": version, "entity_kind": entity_kind},
    )
    return _with_graph(db, _definition_row(db, definition_id))


def get_definition(db: Database, code: str, version: int | None = None) -> Row:
    """One definition with its graph.

    Without a version this is the active version, or the newest draft
    when nothing is active yet -- what an operator asking to "show"
    a workflow means in both cases.
    """
    code = v.require_code(code, "workflow code")
    if version is not None:
        v.require_int(version, "version", 1, 100000)
        row = db.query_one(
            "SELECT * FROM workflow_definitions WHERE code = ? AND version = ?",
            (code, version),
        )
    else:
        row = db.query_one(
            "SELECT * FROM workflow_definitions WHERE code = ?"
            " ORDER BY (status = 'active') DESC, version DESC LIMIT 1",
            (code,),
        )
    if row is None:
        raise NotFoundError(f"no such workflow definition: {code}")
    return _with_graph(db, row)


def active_definition(db: Database, code: str) -> Row:
    """The active version, refused loudly when none is active."""
    code = v.require_code(code, "workflow code")
    row = db.query_one(
        "SELECT * FROM workflow_definitions WHERE code = ? AND status = 'active'"
        " ORDER BY version DESC LIMIT 1",
        (code,),
    )
    if row is None:
        raise StateError(f"workflow {code} has no active version")
    return _with_graph(db, row)


def list_definitions(
    db: Database,
    entity_kind: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if entity_kind is not None:
        entity_kind = v.require_choice(entity_kind, ENTITY_KINDS, "entity kind")
    status = v.check_listing(limit, status, DEFINITION_STATUSES)
    return db.query(
        "SELECT d.*, (SELECT COUNT(*) FROM workflow_instances i"
        "  WHERE i.definition_id = d.id AND i.status = 'active') AS active_instances"
        " FROM workflow_definitions d"
        " WHERE (? IS NULL OR d.entity_kind = ?) AND (? IS NULL OR d.status = ?)"
        " ORDER BY d.code, d.version DESC LIMIT ?",
        (entity_kind, entity_kind, status, status, limit),
    )


@mutation
def activate_definition(db: Database, actor: str, code: str, version: int | None = None) -> Row:
    """Make a version active, superseding the version active until now."""
    definition = get_definition(db, code, version)
    if definition["status"] == "active":
        raise StateError(f"workflow {code} version {definition['version']} is already active")
    if definition["status"] == "retired":
        raise StateError(f"workflow {code} version {definition['version']} is retired")
    report = validate_definition(db, code, int(definition["version"]))
    if report["dead_ends"]:
        # Activating a graph with a non-terminal dead end strands work;
        # unreachable states and cycles stay warnings, dead ends do not.
        raise ConflictError(
            f"workflow {code} has non-terminal dead ends: {', '.join(report['dead_ends'])}"
        )
    db.execute(
        "UPDATE workflow_definitions SET status = 'superseded'"
        " WHERE code = ? AND status = 'active'",
        (code,),
    )
    db.execute(
        "UPDATE workflow_definitions SET status = 'active' WHERE id = ?", (definition["id"],)
    )
    db.audit(
        actor,
        "workflow.activate",
        "workflow_definition",
        int(definition["id"]),
        {"code": code, "version": definition["version"]},
    )
    return get_definition(db, code, int(definition["version"]))


@mutation
def retire_definition(db: Database, actor: str, code: str, version: int | None = None) -> Row:
    definition = get_definition(db, code, version)
    if definition["status"] == "retired":
        raise StateError(f"workflow {code} version {definition['version']} is already retired")
    running = db.query_one(
        "SELECT COUNT(*) AS n FROM workflow_instances"
        " WHERE definition_id = ? AND status = 'active'",
        (definition["id"],),
    )
    if running and int(running["n"]) > 0:
        raise ConflictError(
            f"workflow {code} version {definition['version']} still has"
            f" {running['n']} active instance(s)"
        )
    db.execute(
        "UPDATE workflow_definitions SET status = 'retired' WHERE id = ?", (definition["id"],)
    )
    db.audit(
        actor,
        "workflow.retire",
        "workflow_definition",
        int(definition["id"]),
        {"code": code, "version": definition["version"]},
    )
    return get_definition(db, code, int(definition["version"]))


def validate_definition(db: Database, code: str, version: int | None = None) -> dict[str, Any]:
    """Graph report: unreachable states, dead ends, cycles, terminals.

    ``valid`` means no unreachable state and no non-terminal dead end;
    cycles are listed but do not invalidate, since rework loops are a
    legitimate shape for an approval graph.
    """
    definition = get_definition(db, code, version)
    states: list[Row] = definition["states"]
    transitions: list[Row] = definition["transitions"]
    keys = [str(state["state_key"]) for state in states]
    initial = next(str(s["state_key"]) for s in states if s["is_initial"])
    terminals = sorted(str(s["state_key"]) for s in states if s["is_terminal"])
    reachable = _reachable(initial, transitions)
    unreachable = sorted(set(keys) - reachable)
    has_outgoing = {str(t["from_state"]) for t in transitions}
    dead_ends = sorted(key for key in keys if key not in has_outgoing and key not in terminals)
    # A state is on a cycle when it can reach itself through an edge.
    cycles = sorted(
        key
        for key in keys
        if any(
            str(t["from_state"]) == key and key in _reachable(str(t["to_state"]), transitions)
            for t in transitions
        )
    )
    cannot_finish = sorted(
        key
        for key in keys
        if key not in terminals and not (_reachable(key, transitions) & set(terminals))
    )
    return {
        "code": code,
        "version": definition["version"],
        "status": definition["status"],
        "initial_state": initial,
        "terminal_states": terminals,
        "states": len(keys),
        "transitions": len(transitions),
        "unreachable_states": unreachable,
        "dead_ends": dead_ends,
        "cycle_states": cycles,
        "cannot_reach_terminal": cannot_finish,
        "valid": not unreachable and not dead_ends and not cannot_finish,
    }
