"""Corrective actions: the commitments an incident investigation makes.

An action has an owner and a due date, is completed with evidence, and
is verified by somebody other than the person who completed it --
segregation of duties, because "I fixed it, trust me" is how the same
incident happens twice. Overdue actions escalate by age so the oldest
broken promise surfaces first.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.incidents import get_incident
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.staff import get_staff

ACTION_STATUSES = ("open", "in_progress", "completed", "verified", "cancelled")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "completed", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("verified", "in_progress"),
    "verified": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT a.*, i.code AS incident_code, s.code AS owner_code"
    " FROM corrective_actions a JOIN incidents i ON i.id = a.incident_id"
    " LEFT JOIN staff s ON s.id = a.owner_staff_id"
)


@mutation
def add_action(
    db: Database,
    actor: str,
    code: str,
    incident_code: str,
    description: str,
    due_on: str,
    owner_code: str | None = None,
) -> Row:
    code = v.require_code(code, "action code")
    incident = get_incident(db, incident_code)
    if incident["status"] == "closed":
        raise StateError(f"incident {incident_code} is closed; actions cannot be added")
    due = v.parse_date(due_on, "due date")
    if due.isoformat() < str(incident["occurred_at"])[:10]:
        raise ConflictError("an action cannot be due before the incident occurred")
    owner_id = int(get_staff(db, owner_code)["id"]) if owner_code else None
    ensure_new_code(db, "corrective_actions", code, "action")
    cursor = db.execute(
        "INSERT INTO corrective_actions (code, incident_id, description, owner_staff_id,"
        " due_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            code,
            incident["id"],
            v.require_text(description, "description", 1000),
            owner_id,
            due.isoformat(),
            utc_now(),
        ),
    )
    action_id = int(cursor.lastrowid or 0)
    db.audit(actor, "action.add", "corrective_action", action_id, {"code": code})
    return get_action(db, code)


def get_action(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE a.code = ?", code, "action", "action code")


def list_actions(
    db: Database,
    incident_code: str | None = None,
    status: str | None = None,
    owner_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if status is not None:
        status = v.require_choice(status, ACTION_STATUSES, "status")
    return db.query(
        f"{_SELECT} WHERE (? IS NULL OR i.code = ?) AND (? IS NULL OR a.status = ?)"
        " AND (? IS NULL OR s.code = ?) ORDER BY a.due_on, a.code LIMIT ?",
        (incident_code, incident_code, status, status, owner_code, owner_code, limit),
    )


@mutation
def start_action(db: Database, actor: str, code: str) -> Row:
    action = get_action(db, code)
    check_transition(str(action["status"]), "in_progress", _TRANSITIONS, "action", code)
    db.execute("UPDATE corrective_actions SET status = 'in_progress' WHERE id = ?", (action["id"],))
    db.audit(actor, "action.start", "corrective_action", int(action["id"]), {"code": code})
    return get_action(db, code)


@mutation
def complete_action(db: Database, actor: str, code: str, evidence: str) -> Row:
    action = get_action(db, code)
    check_transition(str(action["status"]), "completed", _TRANSITIONS, "action", code)
    db.execute(
        "UPDATE corrective_actions SET status = 'completed', completed_at = ?,"
        " completed_by = ?, evidence = ? WHERE id = ?",
        (utc_now(), actor, v.require_text(evidence, "evidence", 1000), action["id"]),
    )
    db.audit(actor, "action.complete", "corrective_action", int(action["id"]), {"code": code})
    return get_action(db, code)


@mutation
def verify_action(db: Database, actor: str, code: str) -> Row:
    action = get_action(db, code)
    check_transition(str(action["status"]), "verified", _TRANSITIONS, "action", code)
    if actor == action["completed_by"]:
        raise ConflictError(
            "the person who completed an action cannot verify it;"
            " verification needs a second person"
        )
    db.execute(
        "UPDATE corrective_actions SET status = 'verified', verified_by = ?,"
        " verified_at = ? WHERE id = ?",
        (actor, utc_now(), action["id"]),
    )
    db.audit(actor, "action.verify", "corrective_action", int(action["id"]), {"code": code})
    return get_action(db, code)


@mutation
def cancel_action(db: Database, actor: str, code: str, reason: str) -> Row:
    action = get_action(db, code)
    check_transition(str(action["status"]), "cancelled", _TRANSITIONS, "action", code)
    db.execute(
        "UPDATE corrective_actions SET status = 'cancelled', evidence = ? WHERE id = ?",
        (v.require_text(reason, "reason", 1000), action["id"]),
    )
    db.audit(actor, "action.cancel", "corrective_action", int(action["id"]), {"code": code})
    return get_action(db, code)


def overdue_actions(db: Database, as_of: str) -> list[Row]:
    """Open actions past due, most overdue first, with escalation level."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        f"{_SELECT} WHERE a.status IN ('open', 'in_progress', 'completed')"
        " AND a.due_on < ? ORDER BY a.due_on, a.code",
        (on.isoformat(),),
    )
    result: list[Row] = []
    for row in rows:
        days = (on - date.fromisoformat(str(row["due_on"]))).days
        level = 3 if days > 30 else 2 if days > 7 else 1
        result.append({**row, "days_overdue": days, "escalation_level": level})
    return result


def action_ageing(db: Database, as_of: str) -> list[Row]:
    """Open-action counts in age buckets, for the safety meeting."""
    on = v.parse_date(as_of, "as-of date")
    rows = db.query(
        "SELECT due_on FROM corrective_actions WHERE status IN ('open', 'in_progress', 'completed')"
    )
    buckets = {"not_due": 0, "1_7_days": 0, "8_30_days": 0, "over_30_days": 0}
    for row in rows:
        days = (on - date.fromisoformat(str(row["due_on"]))).days
        if days <= 0:
            buckets["not_due"] += 1
        elif days <= 7:
            buckets["1_7_days"] += 1
        elif days <= 30:
            buckets["8_30_days"] += 1
        else:
            buckets["over_30_days"] += 1
    return [{"bucket": name, "actions": count} for name, count in buckets.items()]
