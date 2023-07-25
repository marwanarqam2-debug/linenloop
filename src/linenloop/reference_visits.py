"""Reference site visits: requested, scheduled, hosted, fed back.

A visit request is checked against consent and the fatigue guard at
request time and again at scheduling time -- consent withdrawn
between the two must stop the visit, not be discovered by the
prospect in the car park. Completion records feedback score and
outcome, which feed the reference's usage counts and average.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import check_transition, ensure_new_code, fetch_by_code
from linenloop.references import eligibility, get_reference

VISIT_STATUSES = ("requested", "scheduled", "completed", "cancelled", "declined")
OUTCOMES = ("won", "lost", "pending", "no_decision", "")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("scheduled", "declined", "cancelled"),
    "scheduled": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
    "declined": (),
}
_SELECT = (
    "SELECT rv.*, rc.code AS reference_code, cu.code AS customer_code,"
    " pc.code AS prospect_customer_code FROM reference_visits rv"
    " JOIN reference_customers rc ON rc.id = rv.reference_id"
    " JOIN customers cu ON cu.id = rc.customer_id"
    " LEFT JOIN customers pc ON pc.id = rv.prospect_customer_id"
)


def _guard(db: Database, reference_code: str, on: date) -> None:
    check = eligibility(db, reference_code, on.isoformat())
    if not check["eligible"]:
        reasons = "; ".join(check["reasons"])
        raise StateError(f"reference {reference_code} cannot host a visit: {reasons}")


@mutation
def request_visit(
    db: Database,
    actor: str,
    code: str,
    reference_code: str,
    requested_on: str | None = None,
    prospect_customer_code: str | None = None,
    prospect_name: str = "",
    visitors: int = 1,
) -> Row:
    code = v.require_code(code, "visit code")
    ensure_new_code(db, "reference_visits", code, "reference visit")
    reference = get_reference(db, reference_code)
    day = v.parse_date(requested_on, "requested date") if requested_on else date.today()
    _guard(db, reference_code, day)
    prospect_id = None
    if prospect_customer_code:
        prospect = get_customer(db, prospect_customer_code)
        if int(prospect["id"]) == int(reference["customer_id"]):
            raise ConflictError("a reference customer cannot be its own prospect")
        prospect_id = int(prospect["id"])
    elif not prospect_name.strip():
        raise StateError("a visit names a prospect customer or a prospect name")
    cursor = db.execute(
        "INSERT INTO reference_visits"
        " (code, reference_id, prospect_customer_id, prospect_name, requested_on,"
        "  visitors, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            reference["id"],
            prospect_id,
            v.optional_text(prospect_name, "prospect name", 200),
            day.isoformat(),
            v.require_int(visitors, "visitors", 1, 100),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "reference.visit_request",
        "reference_visit",
        int(cursor.lastrowid or 0),
        {"code": code, "reference": reference_code},
    )
    return get_visit(db, code)


def get_visit(db: Database, code: str) -> Row:
    return fetch_by_code(db, _SELECT + " WHERE rv.code = ?", code, "reference visit", "visit code")


def list_visits(
    db: Database, reference_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    status = v.check_listing(limit, status, VISIT_STATUSES)
    return db.query(
        _SELECT + " WHERE (? IS NULL OR rc.code = ?) AND (? IS NULL OR rv.status = ?)"
        " ORDER BY rv.requested_on DESC, rv.code LIMIT ?",
        (reference_code, reference_code, status, status, limit),
    )


@mutation
def schedule_visit(db: Database, actor: str, code: str, scheduled_on: str) -> Row:
    visit = get_visit(db, code)
    check_transition(str(visit["status"]), "scheduled", _TRANSITIONS, "visit", code)
    day = v.parse_date(scheduled_on, "scheduled date")
    if day < date.fromisoformat(str(visit["requested_on"])):
        raise ValidationError("scheduled date must not be before the requested date")
    _guard(db, str(visit["reference_code"]), day)
    db.execute(
        "UPDATE reference_visits SET status = 'scheduled', scheduled_on = ? WHERE id = ?",
        (day.isoformat(), visit["id"]),
    )
    db.audit(
        actor,
        "reference.visit_schedule",
        "reference_visit",
        int(visit["id"]),
        {"code": code, "scheduled_on": day.isoformat()},
    )
    return get_visit(db, code)


@mutation
def complete_visit(
    db: Database,
    actor: str,
    code: str,
    feedback_score: int | None = None,
    feedback: str = "",
    outcome: str = "",
    on: str | None = None,
) -> Row:
    visit = get_visit(db, code)
    check_transition(str(visit["status"]), "completed", _TRANSITIONS, "visit", code)
    if feedback_score is not None:
        v.require_int(feedback_score, "feedback score", 1, 5)
    outcome = v.require_choice(outcome, OUTCOMES, "outcome") if outcome else ""
    day = v.parse_date(on, "completed date") if on else date.today()
    if visit["scheduled_on"] and day < date.fromisoformat(str(visit["scheduled_on"])):
        raise ValidationError("completed date must not be before the scheduled date")
    db.execute(
        "UPDATE reference_visits SET status = 'completed', completed_on = ?,"
        " feedback_score = ?, feedback = ?, outcome = ? WHERE id = ?",
        (
            day.isoformat(),
            feedback_score,
            v.optional_text(feedback, "feedback", 2000),
            outcome,
            visit["id"],
        ),
    )
    db.audit(
        actor,
        "reference.visit_complete",
        "reference_visit",
        int(visit["id"]),
        {"code": code, "feedback_score": feedback_score, "outcome": outcome},
    )
    return get_visit(db, code)


@mutation
def set_visit_status(db: Database, actor: str, code: str, status: str) -> Row:
    """Decline or cancel a visit (schedule/complete have their own verbs)."""
    status = v.require_choice(status, ("declined", "cancelled"), "status")
    visit = get_visit(db, code)
    check_transition(str(visit["status"]), status, _TRANSITIONS, "visit", code)
    db.execute("UPDATE reference_visits SET status = ? WHERE id = ?", (status, visit["id"]))
    db.audit(
        actor,
        "reference.visit_status",
        "reference_visit",
        int(visit["id"]),
        {"code": code, "from": visit["status"], "to": status},
    )
    return get_visit(db, code)


def feedback_summary(db: Database, reference_code: str | None = None) -> list[Row]:
    """Completed visits per reference: count, average score, outcomes."""
    return db.query(
        "SELECT rc.code AS reference_code, cu.code AS customer_code,"
        " COUNT(*) AS completed_visits, ROUND(AVG(rv.feedback_score), 2) AS average_feedback,"
        " SUM(CASE WHEN rv.outcome = 'won' THEN 1 ELSE 0 END) AS won,"
        " SUM(CASE WHEN rv.outcome = 'lost' THEN 1 ELSE 0 END) AS lost,"
        " MAX(rv.completed_on) AS last_visit_on"
        " FROM reference_visits rv JOIN reference_customers rc ON rc.id = rv.reference_id"
        " JOIN customers cu ON cu.id = rc.customer_id"
        " WHERE rv.status = 'completed' AND (? IS NULL OR rc.code = ?)"
        " GROUP BY rc.code, cu.code ORDER BY rc.code",
        (reference_code, reference_code),
    )
