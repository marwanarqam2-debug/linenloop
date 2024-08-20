"""Franchise compliance audits and cure periods.

Audits score an agreement (basis points) with an outcome that must
match its score band -- pass >= 8000, conditional 6000..7999, fail
below -- so the record cannot say "pass" over a failing score.
Findings carry severity and an explicit cure period; the due date is
raised_on + cure_days, overdue is derived at a stated as-of date,
cures cite evidence, and critical findings cannot be waived. Overdue
major/critical findings are the cause other modules look for:
renewal, for-cause termination and transfer approval all read them.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError, ValidationError
from linenloop.franchise_agreements import get_agreement
from linenloop.franchise_common import parse_on, require_bps_field, require_days
from linenloop.records import ensure_new_code, fetch_by_code, list_select

AUDIT_KINDS = ("compliance", "financial", "brand", "safety")
AUDIT_STATUSES = ("scheduled", "in_progress", "completed", "cancelled")
OUTCOMES = ("pass", "conditional", "fail")
SEVERITIES = ("minor", "major", "critical")
FINDING_STATUSES = ("open", "cured", "waived")
_SELECT = (
    "SELECT au.*, a.code AS agreement_code, f.code AS franchisee_code "
    "FROM franchise_audits au JOIN franchise_agreements a ON a.id = au.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id"
)
_FINDING_SELECT = (
    "SELECT fi.*, au.code AS audit_code, a.code AS agreement_code, "
    "f.code AS franchisee_code FROM franchise_audit_findings fi "
    "JOIN franchise_audits au ON au.id = fi.audit_id "
    "JOIN franchise_agreements a ON a.id = au.agreement_id "
    "JOIN franchisees f ON f.id = a.franchisee_id"
)


def outcome_for_score(score_bps: int) -> str:
    if score_bps >= 8000:
        return "pass"
    if score_bps >= 6000:
        return "conditional"
    return "fail"


@mutation
def add_audit(
    db: Database,
    actor: str,
    code: str,
    agreement_code: str,
    kind: str,
    scheduled_on: str,
    auditor: str,
) -> Row:
    code = v.require_code(code, "audit code")
    scheduled = parse_on(scheduled_on, "scheduled date")
    agreement = get_agreement(db, agreement_code)
    if agreement["status"] not in ("active", "suspended"):
        raise StateError(
            f"agreement {agreement_code} is {agreement['status']}; audits need a live agreement"
        )
    if not str(agreement["starts_on"]) <= scheduled.isoformat() <= str(agreement["ends_on"]):
        raise ValidationError(f"scheduled date {scheduled_on} is outside the agreement term")
    ensure_new_code(db, "franchise_audits", code, "franchise audit")
    cursor = db.execute(
        "INSERT INTO franchise_audits (code, agreement_id, kind, scheduled_on, auditor,"
        " created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            agreement["id"],
            v.require_choice(kind, AUDIT_KINDS, "audit kind"),
            scheduled.isoformat(),
            v.require_text(auditor, "auditor", 100),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "franchise_audit.add",
        "franchise_audit",
        int(cursor.lastrowid or 0),
        {"code": code, "agreement": agreement_code, "kind": kind},
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE au.code = ?", code, "franchise audit", "audit code")
    row["findings"] = db.query(_FINDING_SELECT + " WHERE au.id = ? ORDER BY fi.code", (row["id"],))
    return row


def list_audits(
    db: Database, status: str | None = None, agreement_code: str | None = None, limit: int = 500
) -> list[Row]:
    checked = v.check_listing(limit, status, AUDIT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "au.scheduled_on, au.code",
        limit,
        ("au.status", checked),
        ("a.code", agreement_code),
    )


@mutation
def set_audit_status(
    db: Database,
    actor: str,
    code: str,
    status: str,
    on: str,
    score_bps: int | None = None,
    outcome: str | None = None,
    reason: str = "",
) -> Row:
    """Start, complete (score + matching outcome) or cancel an audit."""
    status = v.require_choice(status, ("in_progress", "completed", "cancelled"), "status")
    day = parse_on(on, "status date")
    row = get_audit(db, code)
    current = str(row["status"])
    allowed = {
        "scheduled": ("in_progress", "completed", "cancelled"),
        "in_progress": ("completed", "cancelled"),
        "completed": (),
        "cancelled": (),
    }
    if status == current or status not in allowed[current]:
        raise StateError(f"audit {code} cannot move from {current} to {status}")
    if day < date.fromisoformat(str(row["scheduled_on"])):
        raise ValidationError(f"status date {on} precedes the scheduled date {row['scheduled_on']}")
    if status == "completed":
        if score_bps is None or outcome is None:
            raise ValidationError("completing an audit needs an explicit score and outcome")
        score = require_bps_field(score_bps, "score basis points")
        outcome = v.require_choice(outcome, OUTCOMES, "outcome")
        expected = outcome_for_score(score)
        if outcome != expected:
            raise ValidationError(f"score {score} bps is a {expected}, not a {outcome}")
        db.execute(
            "UPDATE franchise_audits SET status = 'completed', completed_on = ?, "
            "score_bps = ?, outcome = ? WHERE id = ?",
            (day.isoformat(), score, outcome, row["id"]),
        )
    elif status == "cancelled":
        reason = v.require_text(reason, "cancel reason")
        db.execute(
            "UPDATE franchise_audits SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
    else:
        db.execute("UPDATE franchise_audits SET status = 'in_progress' WHERE id = ?", (row["id"],))
    db.audit(
        actor,
        f"franchise_audit.{status}",
        "franchise_audit",
        int(row["id"]),
        {
            "code": code,
            "from": current,
            "to": status,
            "on": day.isoformat(),
            "score_bps": score_bps,
            "outcome": outcome,
        },
    )
    return get_audit(db, code)


@mutation
def add_finding(
    db: Database,
    actor: str,
    code: str,
    audit_code: str,
    severity: str,
    description: str,
    raised_on: str,
    cure_days: int,
) -> Row:
    """Raise a finding with its own stated cure period."""
    code = v.require_code(code, "finding code")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    raised = parse_on(raised_on, "raised date")
    cure = require_days(cure_days, "cure days", 1, 365)
    audit = get_audit(db, audit_code)
    if audit["status"] not in ("in_progress", "completed"):
        raise StateError(
            f"audit {audit_code} is {audit['status']}; findings need "
            "an audit under way or completed"
        )
    if raised < date.fromisoformat(str(audit["scheduled_on"])):
        raise ValidationError(f"raised date {raised_on} precedes the audit schedule")
    due = raised + timedelta(days=cure)
    ensure_new_code(db, "franchise_audit_findings", code, "audit finding")
    cursor = db.execute(
        "INSERT INTO franchise_audit_findings (code, audit_id, severity, description,"
        " raised_on, cure_days, due_on, created_by, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            audit["id"],
            severity,
            v.require_text(description, "description", 500),
            raised.isoformat(),
            cure,
            due.isoformat(),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "franchise_finding.add",
        "franchise_audit_finding",
        int(cursor.lastrowid or 0),
        {"code": code, "audit": audit_code, "severity": severity, "due_on": due.isoformat()},
    )
    return get_finding(db, code)


def get_finding(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, _FINDING_SELECT + " WHERE fi.code = ?", code, "audit finding", "finding code"
    )


@mutation
def cure_finding(db: Database, actor: str, code: str, cured_on: str, evidence_ref: str) -> Row:
    cured = parse_on(cured_on, "cured date")
    evidence = v.require_text(evidence_ref, "evidence reference", 200)
    row = get_finding(db, code)
    if row["status"] != "open":
        raise StateError(f"finding {code} is {row['status']}; only open findings cure")
    if cured < date.fromisoformat(str(row["raised_on"])):
        raise ValidationError(f"cured date {cured_on} precedes the raised date")
    db.execute(
        "UPDATE franchise_audit_findings SET status = 'cured', cured_on = ?, "
        "evidence_ref = ? WHERE id = ?",
        (cured.isoformat(), evidence, row["id"]),
    )
    late = cured > date.fromisoformat(str(row["due_on"]))
    db.audit(
        actor,
        "franchise_finding.cure",
        "franchise_audit_finding",
        int(row["id"]),
        {"code": code, "cured_on": cured.isoformat(), "late": late},
    )
    result = get_finding(db, code)
    result["late"] = late
    return result


@mutation
def waive_finding(db: Database, actor: str, code: str, reason: str) -> Row:
    reason = v.require_text(reason, "waive reason")
    row = get_finding(db, code)
    if row["status"] != "open":
        raise StateError(f"finding {code} is {row['status']}; only open findings waive")
    if row["severity"] == "critical":
        raise StateError(f"finding {code} is critical; critical findings cannot be waived")
    db.execute(
        "UPDATE franchise_audit_findings SET status = 'waived', waive_reason = ? WHERE id = ?",
        (reason, row["id"]),
    )
    db.audit(
        actor,
        "franchise_finding.waive",
        "franchise_audit_finding",
        int(row["id"]),
        {"code": code, "reason": reason},
    )
    return get_finding(db, code)


def overdue_findings(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Open findings past their cure date at ``as_of``, worst first."""
    day = parse_on(as_of, "as-of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        _FINDING_SELECT + " WHERE fi.status = 'open' AND fi.due_on < ? "
        "ORDER BY CASE fi.severity WHEN 'critical' THEN 0 WHEN 'major' THEN 1 "
        "ELSE 2 END, fi.due_on, fi.code LIMIT ?",
        (day.isoformat(), limit),
    )
    for row in rows:
        row["days_overdue"] = (day - date.fromisoformat(str(row["due_on"]))).days
        row["escalated"] = row["severity"] == "critical"
    return rows
