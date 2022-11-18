"""Running workflow instances: guarded transitions with an event trail.

An instance pins the active definition version at start, carries a JSON
context (amount, fields guards read), and moves only along transitions
the definition declares. Guards are evaluated against the context and
the actor at transition time:

* ``amount_at_most`` / ``amount_at_least`` compare ``context.amount_cents``
  with the guard value in cents; a missing amount fails closed.
* ``role`` and a transition's ``required_role`` need the actor's staff
  role (staff code equals actor) or ``context.actor_role`` when the
  caller asserts it -- actors are attribution, not authentication, so
  the role is a routing check, not a security boundary.
* ``not_starter`` is the separation-of-duties guard: whoever started
  the instance cannot take that transition.
* ``field_equals`` compares ``context[field]`` as text with the value
  after ``=`` in the guard.

Reaching a terminal state completes the instance. Cancellation is an
explicit act recorded as an event, never a deletion.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.workflows import ENTITY_KINDS, active_definition

INSTANCE_STATUSES = ("active", "completed", "cancelled")
PRIORITIES = ("low", "normal", "high", "urgent")


def actor_role(db: Database, actor: str, context: dict[str, Any]) -> str:
    """The actor's role: asserted in context, else their staff record."""
    asserted = str(context.get("actor_role") or "").strip().lower()
    if asserted:
        return asserted
    row = db.query_one("SELECT role FROM staff WHERE code = ?", (actor,))
    return str(row["role"]) if row else ""


def _context_of(instance: Row) -> dict[str, Any]:
    raw = instance["context"]
    if isinstance(raw, dict):  # already presented by get_instance
        return dict(raw)
    loaded = json.loads(str(raw or "{}"))
    return loaded if isinstance(loaded, dict) else {}


def _present(instance: Row) -> Row:
    return {**instance, "context": _context_of(instance)}


_SELECT = (
    "SELECT i.*, d.code AS definition_code, d.version AS definition_version"
    " FROM workflow_instances i JOIN workflow_definitions d ON d.id = i.definition_id"
)


def get_instance(db: Database, code: str) -> Row:
    row = fetch_by_code(db, f"{_SELECT} WHERE i.code = ?", code, "workflow instance")
    return _present(row)


def list_instances(
    db: Database,
    status: str | None = None,
    entity_kind: str | None = None,
    state: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if entity_kind is not None:
        entity_kind = v.require_choice(entity_kind, ENTITY_KINDS, "entity kind")
    status = v.check_listing(limit, status, INSTANCE_STATUSES)
    rows = db.query(
        f"{_SELECT} WHERE (? IS NULL OR i.status = ?)"
        " AND (? IS NULL OR i.entity_kind = ?) AND (? IS NULL OR i.current_state = ?)"
        " ORDER BY i.started_at, i.code LIMIT ?",
        (status, status, entity_kind, entity_kind, state, state, limit),
    )
    return [_present(row) for row in rows]


def open_instances_for_entity(db: Database, entity_kind: str, entity_code: str) -> list[Row]:
    entity_kind = v.require_choice(entity_kind, ENTITY_KINDS, "entity kind")
    rows = db.query(
        f"{_SELECT} WHERE i.entity_kind = ? AND i.entity_code = ? AND i.status = 'active'"
        " ORDER BY i.started_at, i.code",
        (entity_kind, v.require_code(entity_code, "entity code")),
    )
    return [_present(row) for row in rows]


def open_instances_in_state(db: Database, state: str, limit: int = 500) -> list[Row]:
    """Active instances waiting in one state: an assignee queue by state."""
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        f"{_SELECT} WHERE i.status = 'active' AND i.current_state = ?"
        " ORDER BY i.due_at IS NULL, i.due_at, i.started_at LIMIT ?",
        (v.require_text(state, "state", 64).lower(), limit),
    )
    return [_present(row) for row in rows]


@mutation
def start_instance(
    db: Database,
    actor: str,
    code: str,
    definition_code: str,
    entity_code: str,
    context: dict[str, Any] | None = None,
    priority: str = "normal",
    due_at: str | None = None,
    sla_hours: int | None = None,
    started_at: str | None = None,
) -> Row:
    code = v.require_code(code, "instance code")
    ensure_new_code(db, "workflow_instances", code, "workflow instance")
    definition = active_definition(db, definition_code)
    entity_code = v.require_code(entity_code, "entity code")
    priority = v.require_choice(priority, PRIORITIES, "priority")
    context = dict(context or {})
    if "amount_cents" in context:
        v.require_int(int(context["amount_cents"]), "amount", 0)
    started = v.parse_moment(started_at, "started at") if started_at else None
    started_text = started.isoformat(timespec="seconds") if started else utc_now()
    if due_at and sla_hours is not None:
        raise ValidationError("give either a due time or SLA hours, not both")
    due_text: str | None = None
    if due_at:
        due_text = v.parse_moment(due_at, "due at").isoformat(timespec="seconds")
    elif sla_hours is not None:
        v.require_int(sla_hours, "SLA hours", 1, 24 * 365)
        base = started or datetime.fromisoformat(started_text)
        due_text = (base + timedelta(hours=sla_hours)).isoformat(timespec="seconds")
    # One open instance per entity per definition: a second approval
    # run for the same order would let two quorums race each other.
    clash = db.query_one(
        "SELECT code FROM workflow_instances WHERE definition_id = ?"
        " AND entity_code = ? AND status = 'active'",
        (definition["id"], entity_code),
    )
    if clash:
        raise ConflictError(
            f"{entity_code} already has active instance {clash['code']} under {definition_code}"
        )
    initial = next(str(state["state_key"]) for state in definition["states"] if state["is_initial"])
    cursor = db.execute(
        "INSERT INTO workflow_instances (code, definition_id, entity_kind, entity_code,"
        " current_state, status, started_by, started_at, due_at, priority, context,"
        " created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?)",
        (
            code,
            definition["id"],
            definition["entity_kind"],
            entity_code,
            initial,
            actor,
            started_text,
            due_text,
            priority,
            json.dumps(context, sort_keys=True),
            utc_now(),
        ),
    )
    instance_id = int(cursor.lastrowid or 0)
    db.execute(
        "INSERT INTO workflow_events (instance_id, action, from_state, to_state, actor,"
        " note, created_at) VALUES (?, 'start', '', ?, ?, '', ?)",
        (instance_id, initial, actor, started_text),
    )
    db.audit(
        actor,
        "workflow.start",
        "workflow_instance",
        instance_id,
        {"code": code, "definition": definition_code, "entity": entity_code},
    )
    return get_instance(db, code)


def _check_guard(
    db: Database, instance: Row, transition: Row, actor: str, context: dict[str, Any]
) -> None:
    required_role = str(transition["required_role"] or "")
    if required_role and actor_role(db, actor, context) != required_role:
        raise StateError(
            f"transition {transition['action']} needs role {required_role};"
            f" {actor} does not hold it"
        )
    kind = str(transition["guard_kind"])
    value = str(transition["guard_value"] or "")
    if kind == "none":
        return
    if kind == "not_starter":
        if actor == instance["started_by"]:
            raise StateError("the person who started this instance cannot take this transition")
        return
    if kind == "role":
        if actor_role(db, actor, context) != value:
            raise StateError(f"transition {transition['action']} needs role {value}")
        return
    if kind in ("amount_at_most", "amount_at_least"):
        amount = context.get("amount_cents")
        if amount is None:
            raise StateError(f"guard {kind} needs amount_cents in the instance context")
        amount = int(amount)
        bound = int(value)
        if kind == "amount_at_most" and amount > bound:
            raise StateError(f"amount {amount} exceeds the {bound} cent guard limit")
        if kind == "amount_at_least" and amount < bound:
            raise StateError(f"amount {amount} is below the {bound} cent guard floor")
        return
    if kind == "field_equals":
        field, _, expected = value.partition("=")
        actual = context.get(field.strip())
        if actual is None or str(actual) != expected.strip():
            raise StateError(f"context field {field.strip()} is not {expected.strip()!r}")
        return
    raise StateError(f"unknown guard kind: {kind}")  # pragma: no cover - validated at define


def available_actions(db: Database, code: str) -> list[Row]:
    """Transitions out of the instance's current state (guards unchecked)."""
    instance = get_instance(db, code)
    if instance["status"] != "active":
        return []
    return db.query(
        "SELECT from_state, to_state, action, guard_kind, guard_value, required_role"
        " FROM workflow_transitions WHERE definition_id = ? AND from_state = ?"
        " ORDER BY action",
        (instance["definition_id"], instance["current_state"]),
    )


@mutation
def transition(
    db: Database,
    actor: str,
    code: str,
    action: str,
    note: str = "",
    at: str | None = None,
    context_patch: dict[str, Any] | None = None,
) -> Row:
    instance = get_instance(db, code)
    if instance["status"] != "active":
        raise StateError(f"workflow instance {code} is {instance['status']}")
    action = v.require_text(action, "action", 64).lower()
    row = db.query_one(
        "SELECT * FROM workflow_transitions WHERE definition_id = ?"
        " AND from_state = ? AND action = ?",
        (instance["definition_id"], instance["current_state"], action),
    )
    if row is None:
        allowed = ", ".join(str(a["action"]) for a in available_actions(db, code)) or "none"
        raise StateError(
            f"instance {code} in state {instance['current_state']} has no"
            f" transition {action!r} (available: {allowed})"
        )
    context = {**_context_of(instance), **dict(context_patch or {})}
    _check_guard(db, instance, row, actor, context)
    moment = v.parse_moment(at, "transition time") if at else None
    moment_text = moment.isoformat(timespec="seconds") if moment else utc_now()
    terminal = db.query_one(
        "SELECT is_terminal FROM workflow_states WHERE definition_id = ? AND state_key = ?",
        (instance["definition_id"], row["to_state"]),
    )
    status = "completed" if terminal and int(terminal["is_terminal"]) else "active"
    db.execute(
        "UPDATE workflow_instances SET current_state = ?, status = ?, context = ? WHERE id = ?",
        (row["to_state"], status, json.dumps(context, sort_keys=True), instance["id"]),
    )
    db.execute(
        "INSERT INTO workflow_events (instance_id, action, from_state, to_state, actor,"
        " note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            instance["id"],
            action,
            instance["current_state"],
            row["to_state"],
            actor,
            v.optional_text(note, "note"),
            moment_text,
        ),
    )
    db.audit(
        actor,
        "workflow.transition",
        "workflow_instance",
        int(instance["id"]),
        {"code": code, "action": action, "to": row["to_state"], "status": status},
    )
    return get_instance(db, code)


@mutation
def cancel_instance(db: Database, actor: str, code: str, reason: str = "") -> Row:
    instance = get_instance(db, code)
    if instance["status"] != "active":
        raise StateError(f"workflow instance {code} is already {instance['status']}")
    db.execute("UPDATE workflow_instances SET status = 'cancelled' WHERE id = ?", (instance["id"],))
    db.execute(
        "INSERT INTO workflow_events (instance_id, action, from_state, to_state, actor,"
        " note, created_at) VALUES (?, 'cancel', ?, ?, ?, ?, ?)",
        (
            instance["id"],
            instance["current_state"],
            instance["current_state"],
            actor,
            v.optional_text(reason, "reason"),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "workflow.cancel",
        "workflow_instance",
        int(instance["id"]),
        {"code": code, "state": instance["current_state"]},
    )
    return get_instance(db, code)


def instance_history(db: Database, code: str) -> list[Row]:
    instance = get_instance(db, code)
    return db.query(
        "SELECT action, from_state, to_state, actor, note, created_at"
        " FROM workflow_events WHERE instance_id = ? ORDER BY id",
        (instance["id"],),
    )


def instance_age_hours(instance: Row, as_of: datetime) -> float:
    started = datetime.fromisoformat(str(instance["started_at"]))
    return round((as_of - started).total_seconds() / 3600, 2)
