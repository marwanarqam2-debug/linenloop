"""Audit findings: response, remediation, follow-up verification.

A finding moves open -> response received -> in progress -> ready for
verification -> verified closed, and the verifier may not be the
person who gave the management response. Accepting the risk instead
of fixing it is an explicit terminal status, so accepted findings
stay countable. Repeat findings link to the earlier finding they
repeat, because a repeat major is a different conversation from a
first one. Overdue ageing is derived from due dates, never stored.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.audit_mgmt import get_audit
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import (
    AGEING_BUCKETS,
    SEVERITIES,
    ageing_bucket,
    as_of_date,
    linked_id,
    optional_staff_id,
)

FINDING_CATEGORIES = (
    "operational",
    "safety",
    "environmental",
    "financial",
    "compliance",
    "people",
    "technology",
    "other",
)
FINDING_STATUSES = (
    "open",
    "response_received",
    "in_progress",
    "ready_for_verification",
    "verified_closed",
    "accepted_risk",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("response_received", "accepted_risk"),
    "response_received": ("in_progress", "accepted_risk"),
    "in_progress": ("ready_for_verification", "accepted_risk"),
    "ready_for_verification": ("verified_closed", "in_progress"),
    "verified_closed": (),
    "accepted_risk": (),
}
_OPEN = "f.status NOT IN ('verified_closed', 'accepted_risk')"
_SELECT = (
    "SELECT f.*, a.code AS audit_code, a.kind AS audit_kind, s.code AS owner_code,"
    " ca.code AS corrective_action_code, rep.code AS repeat_of_code"
    " FROM audit_findings f JOIN audit_engagements a ON a.id = f.engagement_id"
    " LEFT JOIN staff s ON s.id = f.owner_staff_id"
    " LEFT JOIN corrective_actions ca ON ca.id = f.corrective_action_id"
    " LEFT JOIN audit_findings rep ON rep.id = f.repeat_of_id"
)


@mutation
def add_finding(
    db: Database,
    actor: str,
    code: str,
    audit_code: str,
    severity: str,
    title: str,
    due_on: str,
    category: str = "operational",
    description: str = "",
    recommendation: str = "",
    owner_code: str | None = None,
    corrective_action_code: str | None = None,
    repeat_of_code: str | None = None,
) -> Row:
    code = v.require_code(code, "finding code")
    audit = get_audit(db, audit_code)
    if audit["status"] in ("planned", "cancelled"):
        raise StateError(
            f"audit {audit_code} is {audit['status']}; findings need fieldwork under way"
        )
    repeat_of_id = linked_id(db, "audit_findings", repeat_of_code, "finding")
    ensure_new_code(db, "audit_findings", code, "audit finding")
    cursor = db.execute(
        "INSERT INTO audit_findings (code, engagement_id, severity, category, title,"
        " description, recommendation, owner_staff_id, corrective_action_id, repeat_of_id,"
        " due_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            audit["id"],
            v.require_choice(severity, SEVERITIES, "severity"),
            v.require_choice(category, FINDING_CATEGORIES, "category"),
            v.require_text(title, "title"),
            v.optional_text(description, "description", 2000),
            v.optional_text(recommendation, "recommendation", 2000),
            optional_staff_id(db, owner_code),
            linked_id(db, "corrective_actions", corrective_action_code, "corrective action"),
            repeat_of_id,
            v.parse_date(due_on, "due date").isoformat(),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "audit_mgmt.finding_add",
        "audit_finding",
        int(cursor.lastrowid or 0),
        {"code": code, "audit": audit_code, "severity": severity},
    )
    return get_finding(db, code)


def get_finding(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE f.code = ?", code, "audit finding", "finding code")


def list_findings(
    db: Database,
    status: str | None = None,
    severity: str | None = None,
    audit_code: str | None = None,
    owner_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, FINDING_STATUSES)
    if severity is not None:
        severity = v.require_choice(severity, SEVERITIES, "severity")
    where, params = optional_where(
        ("f.status", status),
        ("f.severity", severity),
        ("a.code", audit_code),
        ("s.code", owner_code),
    )
    return db.query(f"{_SELECT}{where} ORDER BY f.due_on, f.code LIMIT ?", (*params, limit))


@mutation
def respond_to_finding(
    db: Database,
    actor: str,
    code: str,
    response: str,
    response_on: str,
    due_on: str | None = None,
) -> Row:
    finding = get_finding(db, code)
    check_transition(str(finding["status"]), "response_received", _TRANSITIONS, "finding", code)
    db.execute(
        "UPDATE audit_findings SET status = 'response_received', management_response = ?,"
        " response_by = ?, response_on = ?, due_on = COALESCE(?, due_on) WHERE id = ?",
        (
            v.require_text(response, "management response", 2000),
            actor,
            v.parse_date(response_on, "response date").isoformat(),
            v.parse_date(due_on, "due date").isoformat() if due_on else None,
            finding["id"],
        ),
    )
    db.audit(
        actor, "audit_mgmt.finding_respond", "audit_finding", int(finding["id"]), {"code": code}
    )
    return get_finding(db, code)


@mutation
def set_finding_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, FINDING_STATUSES, "status")
    if status in ("response_received", "verified_closed"):
        raise StateError(f"use the dedicated command to move a finding to {status}")
    finding = get_finding(db, code)
    check_transition(str(finding["status"]), status, _TRANSITIONS, "finding", code)
    db.execute("UPDATE audit_findings SET status = ? WHERE id = ?", (status, finding["id"]))
    db.audit(
        actor,
        "audit_mgmt.finding_status",
        "audit_finding",
        int(finding["id"]),
        {"code": code, "to": status},
    )
    return get_finding(db, code)


@mutation
def verify_finding(
    db: Database,
    actor: str,
    code: str,
    verified_on: str,
    notes: str = "",
    passed: bool = True,
) -> Row:
    """Follow-up verification; a failed check sends the finding back."""
    finding = get_finding(db, code)
    target = "verified_closed" if passed else "in_progress"
    check_transition(str(finding["status"]), target, _TRANSITIONS, "finding", code)
    if passed and actor == finding["response_by"]:
        raise ConflictError(
            "the person who gave the management response cannot verify closure;"
            " verification needs a second person"
        )
    day = v.parse_date(verified_on, "verified date").isoformat()
    if passed:
        db.execute(
            "UPDATE audit_findings SET status = 'verified_closed', verified_by = ?,"
            " verified_on = ?, verification_notes = ? WHERE id = ?",
            (actor, day, v.optional_text(notes, "verification notes", 2000), finding["id"]),
        )
    else:
        db.execute(
            "UPDATE audit_findings SET status = 'in_progress', verification_notes = ? WHERE id = ?",
            (v.require_text(notes, "verification notes", 2000), finding["id"]),
        )
    db.audit(
        actor,
        "audit_mgmt.finding_verify",
        "audit_finding",
        int(finding["id"]),
        {"code": code, "passed": passed},
    )
    return get_finding(db, code)


def overdue_findings(db: Database, as_of: str | None = None) -> list[Row]:
    day = as_of_date(as_of)
    rows = db.query(
        f"{_SELECT} WHERE {_OPEN} AND f.due_on < ? ORDER BY f.due_on, f.code", (day.isoformat(),)
    )
    for row in rows:
        days = (day - date.fromisoformat(str(row["due_on"]))).days
        row["days_overdue"] = days
        row["ageing_bucket"] = ageing_bucket(days)
        row["escalation_level"] = 3 if days > 90 else 2 if days > 30 else 1
    return rows


def findings_ageing(db: Database, as_of: str | None = None) -> list[Row]:
    """Open findings per ageing bucket and severity, repeats counted."""
    day = as_of_date(as_of)
    rows = db.query(
        f"SELECT due_on, severity, repeat_of_id FROM audit_findings f WHERE {_OPEN}"  # noqa: S608
    )
    buckets: dict[str, Row] = {
        name: {"bucket": name, "findings": 0, "critical": 0, "major": 0, "repeats": 0}
        for name in AGEING_BUCKETS
    }
    for row in rows:
        days = (day - date.fromisoformat(str(row["due_on"]))).days
        bucket = buckets[ageing_bucket(days)]
        bucket["findings"] = int(bucket["findings"]) + 1
        if row["severity"] in ("critical", "major"):
            key = str(row["severity"])
            bucket[key] = int(bucket[key]) + 1
        if row["repeat_of_id"]:
            bucket["repeats"] = int(bucket["repeats"]) + 1
    return list(buckets.values())


def findings_summary(db: Database) -> list[Row]:
    """Counts by severity and status, for the audit committee pack."""
    return db.query(
        "SELECT severity, status, COUNT(*) AS findings,"
        " SUM(CASE WHEN repeat_of_id IS NOT NULL THEN 1 ELSE 0 END) AS repeats"
        " FROM audit_findings GROUP BY severity, status ORDER BY severity, status"
    )
