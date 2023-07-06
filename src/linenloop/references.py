"""Reference customers: consent first, fatigue guard always.

A happy customer is not a marketing asset until they say so.
Reference records carry an explicit consent status with dates; only
``granted`` and unexpired consent makes a customer visitable, and
withdrawing consent stops new requests immediately (visits already
scheduled are flagged by the fatigue report, not silently deleted --
someone has to make that phone call). Usage counts and a per-quarter
cap plus a cooldown between visits keep the best reference from
being loved to death by the sales team.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.success_common import quarter_of, require_open_customer

CONSENT_STATUSES = ("pending", "granted", "declined", "withdrawn", "expired")
REFERENCE_STATUSES = ("active", "paused")
_CONSENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("granted", "declined"),
    "granted": ("withdrawn", "expired"),
    "declined": ("pending", "granted"),
    "withdrawn": ("pending", "granted"),
    "expired": ("pending", "granted"),
}
_SELECT = (
    "SELECT r.*, cu.code AS customer_code, cu.name AS customer_name, cu.kind AS customer_kind"
    " FROM reference_customers r JOIN customers cu ON cu.id = r.customer_id"
)


@mutation
def add_reference(
    db: Database,
    actor: str,
    code: str,
    customer_code: str,
    consent_status: str = "pending",
    consent_on: str | None = None,
    consent_expires_on: str | None = None,
    max_visits_per_quarter: int = 2,
    cooldown_days: int = 30,
    contact_name: str = "",
    notes: str = "",
) -> Row:
    code = v.require_code(code, "reference code")
    ensure_new_code(db, "reference_customers", code, "reference customer")
    consent_status = v.require_choice(consent_status, CONSENT_STATUSES, "consent status")
    customer = get_customer(db, customer_code)
    require_open_customer(customer)
    if db.query_one("SELECT id FROM reference_customers WHERE customer_id = ?", (customer["id"],)):
        raise ConflictError(f"customer {customer_code} already has a reference record")
    granted_on, expires_on = _consent_dates(consent_status, consent_on, consent_expires_on)
    cursor = db.execute(
        "INSERT INTO reference_customers"
        " (code, customer_id, consent_status, consent_on, consent_expires_on,"
        "  max_visits_per_quarter, cooldown_days, contact_name, notes, actor, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            customer["id"],
            consent_status,
            granted_on,
            expires_on,
            v.require_int(max_visits_per_quarter, "max visits per quarter", 0, 100),
            v.require_int(cooldown_days, "cooldown days", 0, 3650),
            v.optional_text(contact_name, "contact name", 100),
            v.optional_text(notes, "notes", 1000),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "reference.add",
        "reference_customer",
        int(cursor.lastrowid or 0),
        {"code": code, "customer": customer_code, "consent_status": consent_status},
    )
    return get_reference(db, code)


def _consent_dates(
    status: str, consent_on: str | None, expires_on: str | None
) -> tuple[str | None, str | None]:
    granted = v.parse_date(consent_on, "consent date") if consent_on else None
    expires = v.parse_date(expires_on, "consent expiry date") if expires_on else None
    if status == "granted" and granted is None:
        raise StateError("granted consent needs the date it was given (--consent-on)")
    if granted and expires and expires < granted:
        raise ValidationError("consent expiry must not be before the consent date")
    return (granted.isoformat() if granted else None, expires.isoformat() if expires else None)


def get_reference(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db, _SELECT + " WHERE r.code = ?", code, "reference customer", "reference code"
    )
    row["usage"] = usage_counts(db, code)
    return row


def list_references(
    db: Database, consent_status: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    if consent_status is not None:
        consent_status = v.require_choice(consent_status, CONSENT_STATUSES, "consent status")
    if status is not None:
        status = v.require_choice(status, REFERENCE_STATUSES, "status")
    return db.query(
        _SELECT + " WHERE (? IS NULL OR r.consent_status = ?) AND (? IS NULL OR r.status = ?)"
        " ORDER BY r.code LIMIT ?",
        (consent_status, consent_status, status, status, limit),
    )


@mutation
def set_consent(
    db: Database,
    actor: str,
    code: str,
    consent_status: str,
    consent_on: str | None = None,
    consent_expires_on: str | None = None,
) -> Row:
    consent_status = v.require_choice(consent_status, CONSENT_STATUSES, "consent status")
    reference = get_reference(db, code)
    check_transition(
        str(reference["consent_status"]), consent_status, _CONSENT_TRANSITIONS, "consent", code
    )
    granted_on, expires_on = _consent_dates(
        consent_status,
        consent_on or (str(reference["consent_on"]) if reference["consent_on"] else None),
        consent_expires_on
        or (str(reference["consent_expires_on"]) if reference["consent_expires_on"] else None),
    )
    db.execute(
        "UPDATE reference_customers SET consent_status = ?, consent_on = ?,"
        " consent_expires_on = ? WHERE id = ?",
        (consent_status, granted_on, expires_on, reference["id"]),
    )
    db.audit(
        actor,
        "reference.consent",
        "reference_customer",
        int(reference["id"]),
        {"code": code, "from": reference["consent_status"], "to": consent_status},
    )
    return get_reference(db, code)


@mutation
def set_reference_status(db: Database, actor: str, code: str, status: str) -> Row:
    status = v.require_choice(status, REFERENCE_STATUSES, "status")
    reference = get_reference(db, code)
    check_transition(
        str(reference["status"]),
        status,
        {"active": ("paused",), "paused": ("active",)},
        "reference",
        code,
    )
    db.execute("UPDATE reference_customers SET status = ? WHERE id = ?", (status, reference["id"]))
    db.audit(
        actor,
        "reference.status",
        "reference_customer",
        int(reference["id"]),
        {"code": code, "from": reference["status"], "to": status},
    )
    return get_reference(db, code)


def usage_counts(db: Database, code: str, as_of: str | None = None) -> dict[str, Any]:
    """Visit usage: this quarter, trailing year, last visit, feedback."""
    reference = fetch_by_code(
        db,
        "SELECT id FROM reference_customers WHERE code = ?",
        code,
        "reference customer",
        "reference code",
    )
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    _label, quarter_start, quarter_end = quarter_of(day)
    row = db.query_one(
        "SELECT"
        " SUM(CASE WHEN status IN ('scheduled', 'completed')"
        "      AND COALESCE(scheduled_on, completed_on) BETWEEN ? AND ? THEN 1 ELSE 0 END)"
        "   AS visits_this_quarter,"
        " SUM(CASE WHEN status = 'completed' AND completed_on >= ? THEN 1 ELSE 0 END)"
        "   AS visits_trailing_year,"
        " SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS visits_completed,"
        " SUM(CASE WHEN status = 'requested' THEN 1 ELSE 0 END) AS visits_requested,"
        " MAX(completed_on) AS last_visit_on,"
        " AVG(feedback_score) AS average_feedback"
        " FROM reference_visits WHERE reference_id = ?",
        (
            quarter_start.isoformat(),
            quarter_end.isoformat(),
            (day - timedelta(days=364)).isoformat(),
            reference["id"],
        ),
    )
    counts = {
        key: (row[key] if row else None)
        for key in (
            "visits_this_quarter",
            "visits_trailing_year",
            "visits_completed",
            "visits_requested",
            "last_visit_on",
            "average_feedback",
        )
    }
    for key in (
        "visits_this_quarter",
        "visits_trailing_year",
        "visits_completed",
        "visits_requested",
    ):
        counts[key] = int(counts[key] or 0)
    if counts["average_feedback"] is not None:
        counts["average_feedback"] = round(float(counts["average_feedback"]), 2)
    counts["quarter"] = _label
    return counts


def eligibility(db: Database, code: str, on: str | None = None) -> dict[str, Any]:
    """Can this reference host a visit on a date? Every reason, listed."""
    reference = get_reference(db, code)
    day = v.parse_date(on, "date") if on else date.today()
    reasons: list[str] = []
    if reference["status"] != "active":
        reasons.append(f"reference is {reference['status']}")
    if reference["consent_status"] != "granted":
        reasons.append(f"consent is {reference['consent_status']}, not granted")
    if reference["consent_expires_on"] and str(reference["consent_expires_on"]) < day.isoformat():
        reasons.append(f"consent expired on {reference['consent_expires_on']}")
    usage = usage_counts(db, code, day.isoformat())
    cap = int(reference["max_visits_per_quarter"])
    if int(usage["visits_this_quarter"]) >= cap:
        reasons.append(
            f"fatigue cap reached: {usage['visits_this_quarter']} of {cap}"
            f" visits in {usage['quarter']}"
        )
    last = usage["last_visit_on"]
    cooldown = int(reference["cooldown_days"])
    if last and cooldown:
        next_ok = date.fromisoformat(str(last)) + timedelta(days=cooldown)
        if day < next_ok:
            reasons.append(
                f"in cooldown after visit on {last}; next visit from {next_ok.isoformat()}"
            )
    return {
        "reference_code": code,
        "customer_code": reference["customer_code"],
        "on": day.isoformat(),
        "eligible": not reasons,
        "reasons": reasons,
        "usage": usage,
        "max_visits_per_quarter": cap,
        "cooldown_days": cooldown,
    }


def fatigue_report(db: Database, as_of: str | None = None, within_days: int = 60) -> list[Row]:
    """References at cap, in cooldown, or with consent expiring soon."""
    v.require_int(within_days, "within days", 0, 3650)
    day = v.parse_date(as_of, "as of") if as_of else date.today()
    rows: list[Row] = []
    for reference in list_references(db, limit=10000):
        check = eligibility(db, str(reference["code"]), day.isoformat())
        flags = list(check["reasons"])
        expires = reference["consent_expires_on"]
        if (
            expires
            and reference["consent_status"] == "granted"
            and day <= date.fromisoformat(str(expires)) <= day + timedelta(days=within_days)
        ):
            flags.append(f"consent expires on {expires}")
        scheduled = db.query_one(
            "SELECT COUNT(*) AS n FROM reference_visits WHERE reference_id = ?"
            " AND status = 'scheduled'",
            (reference["id"],),
        )
        if scheduled and int(scheduled["n"]) and reference["consent_status"] != "granted":
            flags.append(f"{scheduled['n']} visit(s) still scheduled without granted consent")
        if flags:
            rows.append(
                {
                    "reference_code": reference["code"],
                    "customer_code": reference["customer_code"],
                    "consent_status": reference["consent_status"],
                    "visits_this_quarter": check["usage"]["visits_this_quarter"],
                    "max_visits_per_quarter": reference["max_visits_per_quarter"],
                    "flags": flags,
                }
            )
    return rows
