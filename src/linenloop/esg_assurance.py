"""Assurance findings and management responses.

Findings are raised against a specific report version with a
severity, category, due date and named raiser. Management responds
with a response and an action plan (a finding can collect several
responses as the plan develops); closing needs a closure note and
at least one response, so a finding cannot be closed silently.
Accepting a finding is a separate, explicit outcome for risks
management chooses to carry. Open major findings block report
finalisation (see :mod:`linenloop.esg_reports`), and overdue
findings are reported against an explicit as-of date.
"""

from __future__ import annotations

from typing import Any

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.esg_common import (
    audit,
    create_row,
    get_row,
    insert_child,
    list_rows,
    stamp,
)
from linenloop.esg_reports import get_report

_SELECT = (
    "SELECT x.*, r.code AS report_code,"
    " (SELECT COUNT(*) FROM esg_finding_responses fr WHERE fr.finding_id = x.id)"
    " AS responses FROM esg_assurance_findings x"
    " JOIN esg_reports r ON r.id = x.report_id"
)
SEVERITIES = ("major", "minor", "observation")
CATEGORIES = (
    "boundary",
    "factor_provenance",
    "categorisation",
    "completeness",
    "calculation",
    "disclosure",
    "evidence",
    "other",
)
STATUSES = ("open", "responded", "closed", "accepted")


def get_finding(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "assurance finding")
    row["response_list"] = db.query(
        "SELECT responder, response, action_plan, due_on, created_at"
        " FROM esg_finding_responses WHERE finding_id = ? ORDER BY id",
        (row["id"],),
    )
    return row


def list_findings(
    db: Database,
    report_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, STATUSES)
    severity_clean = v.require_choice(severity, SEVERITIES, "severity") if severity else None
    return list_rows(
        db,
        _SELECT,
        "x.due_on, x.code",
        limit,
        ("r.code", report_code),
        ("x.status", cleaned),
        ("x.severity", severity_clean),
    )


@mutation
def add_finding(
    db: Database,
    actor: str,
    code: str,
    report_code: str,
    severity: str,
    category: str,
    title: str,
    detail: str,
    raised_on: str,
    due_on: str,
) -> Row:
    code = v.require_code(code, "finding code")
    report = get_report(db, report_code)
    raised = v.parse_date(raised_on, "raised date")
    due = v.parse_date(due_on, "due date")
    if due < raised:
        raise ConflictError("finding due date must not be before its raised date")
    create_row(
        db,
        actor,
        "esg_assurance_findings",
        "esg_finding",
        "assurance finding",
        {
            "code": code,
            "report_id": int(report["id"]),
            "severity": v.require_choice(severity, SEVERITIES, "severity"),
            "category": v.require_choice(category, CATEGORIES, "finding category"),
            "title": v.require_text(title, "title"),
            "detail": v.require_text(detail, "detail", 2000),
            "status": "open",
            "raised_by": actor,
            "raised_on": raised.isoformat(),
            "due_on": due.isoformat(),
            "created_at": stamp(),
        },
        {"code": code, "report": report_code, "severity": severity.strip().lower()},
    )
    return get_finding(db, code)


@mutation
def respond_to_finding(
    db: Database, actor: str, code: str, response: str, action_plan: str, due_on: str
) -> Row:
    finding = get_finding(db, code)
    if finding["status"] not in ("open", "responded"):
        raise StateError(f"assurance finding {code} is {finding['status']}; it takes no responses")
    due = v.parse_date(due_on, "action due date")
    insert_child(
        db,
        "esg_finding_responses",
        {
            "finding_id": int(finding["id"]),
            "responder": actor,
            "response": v.require_text(response, "response", 2000),
            "action_plan": v.require_text(action_plan, "action plan", 2000),
            "due_on": due.isoformat(),
            "created_at": stamp(),
        },
    )
    db.execute(
        "UPDATE esg_assurance_findings SET status = 'responded' WHERE id = ?",
        (finding["id"],),
    )
    audit(
        db,
        actor,
        "esg_finding.respond",
        "esg_finding",
        int(finding["id"]),
        {"code": code},
    )
    return get_finding(db, code)


@mutation
def close_finding(db: Database, actor: str, code: str, outcome: str, on: str, note: str) -> Row:
    """Close or accept a finding, with a note; closing needs a response."""
    outcome = v.require_choice(outcome, ("closed", "accepted"), "finding outcome")
    finding = get_finding(db, code)
    if finding["status"] not in ("open", "responded"):
        raise StateError(f"assurance finding {code} is already {finding['status']}")
    if outcome == "closed" and int(finding["responses"]) == 0:
        raise ConflictError(
            f"assurance finding {code} has no management response; respond before closing"
        )
    closed_on = v.parse_date(on, "closed date").isoformat()
    db.execute(
        "UPDATE esg_assurance_findings SET status = ?, closed_by = ?, closed_on = ?,"
        " closure_note = ? WHERE id = ?",
        (
            outcome,
            actor,
            closed_on,
            v.require_text(note, "closure note", 2000),
            finding["id"],
        ),
    )
    audit(
        db,
        actor,
        f"esg_finding.{outcome}",
        "esg_finding",
        int(finding["id"]),
        {"code": code},
    )
    return get_finding(db, code)


def overdue_findings(db: Database, as_of: str) -> dict[str, Any]:
    """Open/responded findings past due at an explicit as-of date."""
    as_of_date = v.parse_date(as_of, "as of")
    rows = [
        row
        for row in list_findings(db, limit=10000)
        if row["status"] in ("open", "responded") and str(row["due_on"]) < as_of_date.isoformat()
    ]
    for row in rows:
        row["days_overdue"] = (as_of_date - v.parse_date(str(row["due_on"]))).days
    return {
        "as_of": as_of_date.isoformat(),
        "overdue": rows,
        "major_overdue": sum(1 for row in rows if row["severity"] == "major"),
    }
