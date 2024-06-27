"""Corrective actions and re-audits for hygiene audits.

Split from :mod:`linenloop.fb_hygiene` so the scoring core and the
follow-up workflow each stay reviewable: actions carry owners and
due dates, verification is a separate step from doing, and a
conditional or failed audit schedules a re-audit copying the
checklist so both audits measure the same thing.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_hygiene import ACTION_STATUSES, SEVERITIES, audit_items, get_audit
from linenloop.foodbev_common import fetch_audit, require_count
from linenloop.records import check_transition, ensure_new_code

_ACTION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("done",),
    "done": ("verified", "open"),
    "verified": (),
}


@mutation
def add_action(
    db: Database,
    actor: str,
    code: str,
    description: str,
    owner: str,
    due_on: str,
    severity: str,
) -> Row:
    """A corrective action; due after the audit was scheduled, owned
    by a named person (a team is not an owner)."""
    due = v.parse_date(due_on, "due date")
    row = fetch_audit(db, code)
    if row["status"] == "cancelled":
        raise StateError(f"hygiene audit {code} is cancelled")
    if due < v.parse_date(str(row["scheduled_on"]), "scheduled date"):
        raise ValidationError("due date must not be before the audit was scheduled")
    cursor = db.execute(
        "INSERT INTO hygiene_actions (audit_id, description, owner, due_on, severity,"
        " actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            v.require_text(description, "description", 300),
            v.require_text(owner, "owner", 100),
            due.isoformat(),
            v.require_choice(severity, SEVERITIES, "severity"),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "hygiene_audit.action",
        "hygiene_audit",
        int(row["id"]),
        {"code": code, "action_id": int(cursor.lastrowid or 0), "severity": severity},
    )
    return get_audit(db, code)


@mutation
def set_action_status(
    db: Database, actor: str, code: str, action_id: int, status: str, on: str
) -> Row:
    status = v.require_choice(status, ACTION_STATUSES, "action status")
    day = v.parse_date(on, "status date")
    row = fetch_audit(db, code)
    action = db.query_one(
        "SELECT * FROM hygiene_actions WHERE id = ? AND audit_id = ?", (action_id, row["id"])
    )
    if action is None:
        raise ConflictError(f"hygiene audit {code} has no corrective action {action_id}")
    check_transition(
        str(action["status"]), status, _ACTION_TRANSITIONS, "corrective action", str(action_id)
    )
    db.execute(
        "UPDATE hygiene_actions SET status = ?, closed_on = ? WHERE id = ?",
        (status, day.isoformat() if status == "verified" else None, action_id),
    )
    db.audit(
        actor,
        "hygiene_audit.action_status",
        "hygiene_audit",
        int(row["id"]),
        {"code": code, "action_id": action_id, "to": status},
    )
    return get_audit(db, code)


@mutation
def schedule_reaudit(
    db: Database, actor: str, code: str, new_code: str, within_days: int, auditor: str
) -> Row:
    """Schedule the re-audit a conditional/failed outcome demands,
    copying the checklist so both audits measure the same thing."""
    days = require_count(within_days, "within days", 1, 365)
    row = fetch_audit(db, code)
    if row["status"] != "completed" or row["outcome"] == "pass":
        raise StateError(
            f"hygiene audit {code} outcome is {row['outcome'] or row['status']};"
            " only conditional or failed audits schedule a re-audit"
        )
    existing = db.query_one(
        "SELECT code FROM hygiene_audits WHERE parent_audit_id = ?"
        " AND status IN ('scheduled', 'in_progress')",
        (row["id"],),
    )
    if existing:
        raise ConflictError(f"hygiene audit {code} already has re-audit {existing['code']} open")
    new_code = v.require_code(new_code, "re-audit code")
    ensure_new_code(db, "hygiene_audits", new_code, "hygiene audit")
    due = v.parse_date(str(row["completed_on"]), "completed date") + timedelta(days=days)
    cursor = db.execute(
        "INSERT INTO hygiene_audits (code, customer_id, site_id, programme_id, auditor,"
        " scheduled_on, pass_threshold_bps, parent_audit_id, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new_code,
            row["customer_id"],
            row["site_id"],
            row["programme_id"],
            v.require_text(auditor, "auditor", 100),
            due.isoformat(),
            row["pass_threshold_bps"],
            row["id"],
            actor,
            utc_now(),
        ),
    )
    new_id = int(cursor.lastrowid or 0)
    for item in audit_items(db, int(row["id"])):
        db.execute(
            "INSERT INTO hygiene_audit_items (audit_id, category, label, max_points, critical)"
            " VALUES (?, ?, ?, ?, ?)",
            (new_id, item["category"], item["label"], item["max_points"], item["critical"]),
        )
    db.audit(
        actor,
        "hygiene_audit.reaudit",
        "hygiene_audit",
        new_id,
        {"code": new_code, "parent": code, "scheduled_on": due.isoformat()},
    )
    return get_audit(db, new_code)


def overdue_actions(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    day = v.parse_date(as_of, "as-of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        "SELECT act.*, a.code AS audit_code, s.code AS site_code FROM hygiene_actions act"
        " JOIN hygiene_audits a ON a.id = act.audit_id"
        " JOIN customer_sites s ON s.id = a.site_id"
        " WHERE act.status = 'open' AND act.due_on < ? ORDER BY act.due_on, act.id LIMIT ?",
        (day.isoformat(), limit),
    )
    for row in rows:
        row["days_overdue"] = (day - v.parse_date(str(row["due_on"]), "due date")).days
    return rows
