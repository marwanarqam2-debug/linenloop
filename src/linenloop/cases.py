"""Complaint and case management with SLA timers.

A case is a customer's problem with a clock on it: first response
and resolution deadlines derive from severity at opening, every touch
is an event, and breaching a deadline is a reportable fact, not a
feeling. Resolution requires a root cause for major and critical
cases -- closing a serious complaint without one guarantees its
sequel. Reopening keeps the original clock visible alongside the new
one through the event history.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from linenloop import validation as v
from linenloop.billing import get_invoice
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.deliveries import get_delivery
from linenloop.errors import StateError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.sites import get_site

CASE_KINDS = (
    "shortage",
    "quality",
    "damage",
    "late_delivery",
    "billing",
    "hygiene",
    "staff_conduct",
    "other",
)
SEVERITIES = ("minor", "major", "critical")
CASE_STATUSES = ("open", "investigating", "waiting_customer", "resolved", "closed")

# severity -> (first response hours, resolution hours)
SLA_HOURS: dict[str, tuple[int, int]] = {
    "critical": (2, 24),
    "major": (8, 72),
    "minor": (24, 240),
}

_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating", "waiting_customer", "resolved"),
    "investigating": ("waiting_customer", "resolved"),
    "waiting_customer": ("investigating", "resolved"),
    "resolved": ("closed", "investigating"),
    "closed": (),
}

_SELECT = (
    "SELECT c.*, cu.code AS customer_code, s.code AS site_code,"
    " d.code AS delivery_code, i.code AS invoice_code"
    " FROM cases c JOIN customers cu ON cu.id = c.customer_id"
    " LEFT JOIN customer_sites s ON s.id = c.site_id"
    " LEFT JOIN deliveries d ON d.id = c.delivery_id"
    " LEFT JOIN invoices i ON i.id = c.invoice_id"
)


def _event(db: Database, case_id: int, kind: str, actor: str, note: str = "") -> None:
    db.execute(
        "INSERT INTO case_events (case_id, event_kind, actor, note, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (case_id, kind, actor, v.optional_text(note, "note", 1000), utc_now()),
    )


@mutation
def open_case(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    kind: str,
    subject: str,
    severity: str = "minor",
    description: str = "",
    site_code: str | None = None,
    delivery_code: str | None = None,
    invoice_code: str | None = None,
    assignee: str = "",
    opened_at: str | None = None,
) -> Row:
    code = v.require_code(code, "case code")
    ensure_new_code(db, "cases", code, "case")
    kind = v.require_choice(kind, CASE_KINDS, "case kind")
    severity = v.require_choice(severity, SEVERITIES, "severity")
    customer = get_customer(db, customer_code)
    site_id = int(get_site(db, customer_code, site_code)["id"]) if site_code else None
    delivery_id = None
    if delivery_code:
        delivery = get_delivery(db, delivery_code)
        if str(delivery["customer_code"]) != customer_code:
            raise StateError(
                f"delivery {delivery_code} belongs to {delivery['customer_code']},"
                f" not {customer_code}"
            )
        delivery_id = int(delivery["id"])
    invoice_id = None
    if invoice_code:
        invoice = get_invoice(db, invoice_code)
        if str(invoice["customer_code"]) != customer_code:
            raise StateError(
                f"invoice {invoice_code} belongs to {invoice['customer_code']}, not {customer_code}"
            )
        invoice_id = int(invoice["id"])
    opened = (
        v.parse_moment(opened_at, "opened at") if opened_at else datetime.fromisoformat(utc_now())
    )
    response_hours, resolution_hours = SLA_HOURS[severity]
    cursor = db.execute(
        "INSERT INTO cases (code, customer_id, site_id, kind, severity, subject,"
        " description, assignee, opened_at, first_response_due, resolution_due,"
        " delivery_id, invoice_id, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            site_id,
            kind,
            severity,
            v.require_text(subject, "subject", 300),
            v.optional_text(description, "description", 2000),
            v.optional_text(assignee, "assignee", 100),
            opened.isoformat(timespec="seconds"),
            (opened + timedelta(hours=response_hours)).isoformat(timespec="seconds"),
            (opened + timedelta(hours=resolution_hours)).isoformat(timespec="seconds"),
            delivery_id,
            invoice_id,
            actor,
            utc_now(),
        ),
    )
    case_id = int(cursor.lastrowid or 0)
    _event(db, case_id, "opened", actor, subject)
    db.audit(actor, "case.open", "case", case_id, {"code": code, "severity": severity})
    return get_case(db, code)


def get_case(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE c.code = ?", code, "case", "case code")


def list_cases(
    db: Database,
    customer_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
    assignee: str | None = None,
    limit: int = 500,
) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, CASE_STATUSES, "status")
    if severity is not None:
        severity = v.require_choice(severity, SEVERITIES, "severity")
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR cu.code = ?) AND (? IS NULL OR c.status = ?)"
        " AND (? IS NULL OR c.severity = ?) AND (? IS NULL OR c.assignee = ?)"
        " ORDER BY c.resolution_due, c.code LIMIT ?",
        (
            customer_code,
            customer_code,
            status,
            status,
            severity,
            severity,
            assignee,
            assignee,
            limit,
        ),
    )


@mutation
def assign_case(db: Database, actor: str, code: str, assignee: str) -> Row:
    case = get_case(db, code)
    if case["status"] in ("resolved", "closed"):
        raise StateError(f"case {code} is {case['status']}; assignment is moot")
    assignee = v.require_text(assignee, "assignee", 100)
    db.execute("UPDATE cases SET assignee = ? WHERE id = ?", (assignee, case["id"]))
    _event(db, int(case["id"]), "assigned", actor, assignee)
    db.audit(actor, "case.assign", "case", int(case["id"]), {"assignee": assignee})
    return get_case(db, code)


@mutation
def respond_case(db: Database, actor: str, code: str, note: str, at: str | None = None) -> Row:
    """Record a customer-facing response; the first one stops that clock."""
    case = get_case(db, code)
    if case["status"] in ("resolved", "closed"):
        raise StateError(f"case {code} is {case['status']}; reopen before responding")
    stamp = v.parse_moment(at, "responded at").isoformat(timespec="seconds") if at else utc_now()
    if case["first_responded_at"] is None:
        db.execute("UPDATE cases SET first_responded_at = ? WHERE id = ?", (stamp, case["id"]))
    if case["status"] == "open":
        db.execute("UPDATE cases SET status = 'investigating' WHERE id = ?", (case["id"],))
    _event(db, int(case["id"]), "response", actor, note)
    db.audit(actor, "case.respond", "case", int(case["id"]), {"code": code})
    return get_case(db, code)


@mutation
def set_case_status(db: Database, actor: str, code: str, status: str, note: str = "") -> Row:
    status = v.require_choice(status, CASE_STATUSES, "status")
    case = get_case(db, code)
    check_transition(str(case["status"]), status, _TRANSITIONS, "case", code)
    if status == "resolved":
        raise StateError("resolve with resolve_case so the resolution is recorded")
    db.execute("UPDATE cases SET status = ? WHERE id = ?", (status, case["id"]))
    if status == "closed":
        db.execute("UPDATE cases SET closed_at = ? WHERE id = ?", (utc_now(), case["id"]))
    _event(db, int(case["id"]), f"status:{status}", actor, note)
    db.audit(actor, "case.status", "case", int(case["id"]), {"from": case["status"], "to": status})
    return get_case(db, code)


@mutation
def resolve_case(
    db: Database,
    actor: str,
    code: str,
    resolution: str,
    root_cause: str = "",
    at: str | None = None,
) -> Row:
    case = get_case(db, code)
    if case["status"] in ("resolved", "closed"):
        raise StateError(f"case {code} is already {case['status']}")
    resolution = v.require_text(resolution, "resolution", 2000)
    if case["severity"] in ("major", "critical") and not root_cause.strip():
        raise StateError(f"a {case['severity']} case needs a root cause before it resolves")
    stamp = v.parse_moment(at, "resolved at").isoformat(timespec="seconds") if at else utc_now()
    db.execute(
        "UPDATE cases SET status = 'resolved', resolution = ?, root_cause = ?,"
        " resolved_at = ? WHERE id = ?",
        (resolution, v.optional_text(root_cause, "root cause", 1000), stamp, case["id"]),
    )
    _event(db, int(case["id"]), "resolved", actor, resolution)
    db.audit(actor, "case.resolve", "case", int(case["id"]), {"code": code})
    return get_case(db, code)


@mutation
def reopen_case(db: Database, actor: str, code: str, reason: str) -> Row:
    """Reopen a resolved case; the SLA clock restarts from reopening.

    The original deadlines stay in the event history; the live
    deadlines move, because the customer is waiting again now.
    """
    case = get_case(db, code)
    if case["status"] != "resolved":
        raise StateError(f"case {code} is {case['status']}; only resolved cases reopen")
    now = datetime.fromisoformat(utc_now())
    _response, resolution_hours = SLA_HOURS[str(case["severity"])]
    db.execute(
        "UPDATE cases SET status = 'investigating', resolved_at = NULL,"
        " resolution_due = ? WHERE id = ?",
        ((now + timedelta(hours=resolution_hours)).isoformat(timespec="seconds"), case["id"]),
    )
    _event(db, int(case["id"]), "reopened", actor, v.require_text(reason, "reason", 1000))
    db.audit(actor, "case.reopen", "case", int(case["id"]), {"code": code})
    return get_case(db, code)


def case_events(db: Database, code: str) -> list[Row]:
    case = get_case(db, code)
    return db.query(
        "SELECT event_kind, actor, note, created_at FROM case_events WHERE case_id = ? ORDER BY id",
        (case["id"],),
    )


def sla_breaches(db: Database, as_of: str) -> list[Row]:
    """Open cases past a deadline, and resolved cases that breached.

    Both matter: the first list is work to do today, the second is
    the honest record for the service review.
    """
    moment = v.parse_moment(as_of, "as of").isoformat(timespec="seconds")
    return db.query(
        "SELECT c.code, cu.code AS customer_code, c.severity, c.status,"
        " c.first_response_due, c.first_responded_at, c.resolution_due, c.resolved_at,"
        " CASE WHEN c.first_responded_at IS NULL AND c.first_response_due < ?"
        "   THEN 'response_overdue'"
        "  WHEN c.first_responded_at IS NOT NULL"
        "   AND c.first_responded_at > c.first_response_due THEN 'response_late'"
        "  WHEN c.resolved_at IS NULL AND c.resolution_due < ?"
        "   THEN 'resolution_overdue'"
        "  WHEN c.resolved_at IS NOT NULL AND c.resolved_at > c.resolution_due"
        "   THEN 'resolution_late' END AS breach"
        " FROM cases c JOIN customers cu ON cu.id = c.customer_id"
        " WHERE c.status != 'closed' AND ("
        "   (c.first_responded_at IS NULL AND c.first_response_due < ?)"
        "   OR (c.first_responded_at IS NOT NULL"
        "       AND c.first_responded_at > c.first_response_due)"
        "   OR (c.resolved_at IS NULL AND c.resolution_due < ?"
        "       AND c.status != 'resolved')"
        "   OR (c.resolved_at IS NOT NULL AND c.resolved_at > c.resolution_due))"
        " ORDER BY c.resolution_due, c.code",
        (moment, moment, moment, moment),
    )


def case_ageing(db: Database, as_of: str) -> list[Row]:
    """Open cases by age bucket and severity."""
    moment = v.parse_moment(as_of, "as of").isoformat(timespec="seconds")
    return db.query(
        "SELECT severity,"
        " SUM(CASE WHEN age_hours < 24 THEN 1 ELSE 0 END) AS under_1_day,"
        " SUM(CASE WHEN age_hours BETWEEN 24 AND 72 THEN 1 ELSE 0 END) AS days_1_3,"
        " SUM(CASE WHEN age_hours BETWEEN 72 AND 168 THEN 1 ELSE 0 END) AS days_3_7,"
        " SUM(CASE WHEN age_hours > 168 THEN 1 ELSE 0 END) AS over_7_days,"
        " COUNT(*) AS open_cases"
        " FROM (SELECT severity,"
        "   (julianday(?) - julianday(opened_at)) * 24 AS age_hours"
        "   FROM cases WHERE status IN ('open', 'investigating', 'waiting_customer'))"
        " GROUP BY severity ORDER BY severity",
        (moment,),
    )


def case_summary(db: Database, period_start: str, period_end: str) -> list[Row]:
    """Cases opened in a period by kind and severity, with SLA outcomes."""
    start, end = v.parse_period(period_start, period_end)
    return db.query(
        "SELECT kind, severity, COUNT(*) AS cases,"
        " SUM(CASE WHEN status IN ('resolved', 'closed') THEN 1 ELSE 0 END) AS resolved,"
        " SUM(CASE WHEN first_responded_at IS NOT NULL"
        "   AND first_responded_at <= first_response_due THEN 1 ELSE 0 END)"
        "   AS responded_in_sla,"
        " SUM(CASE WHEN resolved_at IS NOT NULL"
        "   AND resolved_at <= resolution_due THEN 1 ELSE 0 END) AS resolved_in_sla,"
        " ROUND(AVG(CASE WHEN resolved_at IS NOT NULL"
        "   THEN (julianday(resolved_at) - julianday(opened_at)) * 24 END), 1)"
        "   AS average_resolution_hours"
        " FROM cases WHERE substr(opened_at, 1, 10) BETWEEN ? AND ?"
        " GROUP BY kind, severity ORDER BY kind, severity",
        (start.isoformat(), end.isoformat()),
    )
