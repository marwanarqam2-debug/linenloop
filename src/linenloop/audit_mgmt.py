"""Audit management: internal and external engagements.

An engagement is planned, run, and completed with a report reference
and an overall opinion; completing one while critical findings are
still open is refused, because the report would claim assurance the
findings contradict. Findings themselves live in
:mod:`linenloop.audit_findings`. This is management of audits, not
the audit trail (``audit`` CLI group) or audit-log analytics.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code, optional_where
from linenloop.risk_common import optional_plant_id, optional_staff_id

AUDIT_KINDS = ("internal", "external")
AUDIT_STATUSES = ("planned", "in_progress", "reporting", "completed", "cancelled")
AUDIT_OPINIONS = ("satisfactory", "needs_improvement", "unsatisfactory")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("reporting", "cancelled"),
    "reporting": ("completed", "in_progress"),
    "completed": (),
    "cancelled": (),
}
_SELECT = (
    "SELECT a.*, s.code AS lead_code, p.code AS plant_code,"
    " (SELECT COUNT(*) FROM audit_findings f WHERE f.engagement_id = a.id) AS findings,"
    " (SELECT COUNT(*) FROM audit_findings f WHERE f.engagement_id = a.id"
    "   AND f.status NOT IN ('verified_closed', 'accepted_risk')) AS open_findings,"
    " (SELECT COUNT(*) FROM audit_findings f WHERE f.engagement_id = a.id"
    "   AND f.severity = 'critical'"
    "   AND f.status NOT IN ('verified_closed', 'accepted_risk')) AS open_critical"
    " FROM audit_engagements a LEFT JOIN staff s ON s.id = a.lead_staff_id"
    " LEFT JOIN plants p ON p.id = a.plant_id"
)


@mutation
def plan_audit(
    db: Database,
    actor: str,
    code: str,
    kind: str,
    title: str,
    planned_start_on: str,
    planned_end_on: str,
    scope: str = "",
    auditor: str = "",
    lead_code: str | None = None,
    plant_code: str | None = None,
) -> Row:
    code = v.require_code(code, "audit code")
    start = v.parse_date(planned_start_on, "planned start date")
    end = v.parse_date(planned_end_on, "planned end date")
    if end < start:
        raise ConflictError("planned end date cannot precede the planned start date")
    kind = v.require_choice(kind, AUDIT_KINDS, "audit kind")
    if kind == "external" and not auditor.strip():
        raise ConflictError("an external audit must name the auditor")
    ensure_new_code(db, "audit_engagements", code, "audit engagement")
    cursor = db.execute(
        "INSERT INTO audit_engagements (code, kind, title, scope, auditor, lead_staff_id,"
        " plant_id, planned_start_on, planned_end_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            kind,
            v.require_text(title, "title"),
            v.optional_text(scope, "scope", 2000),
            v.optional_text(auditor, "auditor", 120),
            optional_staff_id(db, lead_code),
            optional_plant_id(db, plant_code),
            start.isoformat(),
            end.isoformat(),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "audit_mgmt.plan",
        "audit_engagement",
        int(cursor.lastrowid or 0),
        {"code": code, "kind": kind},
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_SELECT} WHERE a.code = ?", code, "audit engagement", "audit code")


def list_audits(
    db: Database,
    status: str | None = None,
    kind: str | None = None,
    plant_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, AUDIT_STATUSES)
    if kind is not None:
        kind = v.require_choice(kind, AUDIT_KINDS, "audit kind")
    where, params = optional_where(("a.status", status), ("a.kind", kind), ("p.code", plant_code))
    return db.query(
        f"{_SELECT}{where} ORDER BY a.planned_start_on, a.code LIMIT ?", (*params, limit)
    )


@mutation
def start_audit(db: Database, actor: str, code: str, actual_start_on: str) -> Row:
    audit = get_audit(db, code)
    check_transition(str(audit["status"]), "in_progress", _TRANSITIONS, "audit", code)
    db.execute(
        "UPDATE audit_engagements SET status = 'in_progress', actual_start_on = ? WHERE id = ?",
        (v.parse_date(actual_start_on, "actual start date").isoformat(), audit["id"]),
    )
    db.audit(actor, "audit_mgmt.start", "audit_engagement", int(audit["id"]), {"code": code})
    return get_audit(db, code)


@mutation
def set_audit_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, AUDIT_STATUSES, "status")
    if status in ("in_progress", "completed"):
        raise StateError(f"use the dedicated command to move an audit to {status}")
    audit = get_audit(db, code)
    check_transition(str(audit["status"]), status, _TRANSITIONS, "audit", code)
    db.execute("UPDATE audit_engagements SET status = ? WHERE id = ?", (status, audit["id"]))
    db.audit(
        actor,
        "audit_mgmt.status",
        "audit_engagement",
        int(audit["id"]),
        {"code": code, "to": status},
    )
    return get_audit(db, code)


@mutation
def complete_audit(
    db: Database,
    actor: str,
    code: str,
    actual_end_on: str,
    report_reference: str,
    overall_opinion: str,
) -> Row:
    audit = get_audit(db, code)
    check_transition(str(audit["status"]), "completed", _TRANSITIONS, "audit", code)
    if int(audit["open_critical"]) > 0:
        raise ConflictError(
            f"audit {code} still has {audit['open_critical']} open critical finding(s);"
            " verify or formally accept them before completing"
        )
    end = v.parse_date(actual_end_on, "actual end date")
    if audit["actual_start_on"] and end.isoformat() < str(audit["actual_start_on"]):
        raise ConflictError("actual end date cannot precede the actual start date")
    db.execute(
        "UPDATE audit_engagements SET status = 'completed', actual_end_on = ?,"
        " report_reference = ?, overall_opinion = ? WHERE id = ?",
        (
            end.isoformat(),
            v.require_text(report_reference, "report reference", 120),
            v.require_choice(overall_opinion, AUDIT_OPINIONS, "overall opinion"),
            audit["id"],
        ),
    )
    db.audit(
        actor,
        "audit_mgmt.complete",
        "audit_engagement",
        int(audit["id"]),
        {"code": code, "opinion": overall_opinion},
    )
    return get_audit(db, code)


def audit_programme(db: Database, period_start: str, period_end: str) -> dict[str, object]:
    """Planned versus completed engagements whose planned start is in period."""
    start, end = v.parse_period(period_start, period_end)
    rows = db.query(
        "SELECT kind, status, COUNT(*) AS audits FROM audit_engagements"
        " WHERE planned_start_on BETWEEN ? AND ? GROUP BY kind, status ORDER BY kind, status",
        (start.isoformat(), end.isoformat()),
    )
    planned = sum(int(row["audits"]) for row in rows if row["status"] != "cancelled")
    completed = sum(int(row["audits"]) for row in rows if row["status"] == "completed")
    from linenloop.risk_common import percent

    return {
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "by_kind_status": rows,
        "planned": planned,
        "completed": completed,
        "completion_percent": percent(completed, planned),
    }
