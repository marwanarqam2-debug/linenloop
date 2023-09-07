"""Risk controls and reviews: what mitigates a risk, and re-scoring it.

Controls link to a risk (and optionally to the corrective action that
created them), carry an effectiveness rating, and are tested on a
schedule; a failed test stays visible in control health until a
passing retest. Reviews snapshot the inherent/residual scores at
review time and move the review due date, so score history is
reconstructable rather than overwritten.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import ensure_new_code, fetch_by_code, list_select, optional_where
from linenloop.risk_common import linked_id, optional_staff_id
from linenloop.risk_register import get_risk

CONTROL_KINDS = ("preventive", "detective", "corrective")
CONTROL_STATUSES = ("planned", "active", "retired")
CONTROL_TEST_RESULTS = ("pass", "fail")
REVIEW_OUTCOMES = ("unchanged", "improved", "worsened", "escalated")


@mutation
def add_control(
    db: Database,
    actor: str,
    code: str,
    risk_code: str,
    kind: str,
    description: str,
    owner_code: str | None = None,
    corrective_action_code: str | None = None,
    effectiveness: int = 3,
    status: str = "planned",
    test_due_on: str | None = None,
) -> Row:
    code = v.require_code(code, "control code")
    risk = get_risk(db, risk_code)
    if risk["status"] == "closed":
        raise StateError(f"risk {risk_code} is closed; controls cannot be added")
    v.require_int(effectiveness, "effectiveness", 1, 5)
    ensure_new_code(db, "risk_controls", code, "control")
    cursor = db.execute(
        "INSERT INTO risk_controls (code, risk_id, kind, description, owner_staff_id,"
        " corrective_action_id, effectiveness, status, test_due_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            risk["id"],
            v.require_choice(kind, CONTROL_KINDS, "control kind"),
            v.require_text(description, "description", 1000),
            optional_staff_id(db, owner_code),
            linked_id(db, "corrective_actions", corrective_action_code, "corrective action"),
            effectiveness,
            v.require_choice(status, CONTROL_STATUSES, "status"),
            v.parse_date(test_due_on, "test due date").isoformat() if test_due_on else None,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "risk.control_add",
        "risk_control",
        int(cursor.lastrowid or 0),
        {"code": code, "risk": risk_code},
    )
    return get_control(db, code)


_CONTROL_SELECT = (
    "SELECT c.*, r.code AS risk_code, s.code AS owner_code, a.code AS corrective_action_code"
    " FROM risk_controls c JOIN risk_entries r ON r.id = c.risk_id"
    " LEFT JOIN staff s ON s.id = c.owner_staff_id"
    " LEFT JOIN corrective_actions a ON a.id = c.corrective_action_id"
)


def get_control(db: Database, code: str) -> Row:
    return fetch_by_code(db, f"{_CONTROL_SELECT} WHERE c.code = ?", code, "control", "control code")


def list_controls(
    db: Database,
    risk_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, CONTROL_STATUSES)
    return list_select(
        db,
        _CONTROL_SELECT,
        "c.code",
        limit,
        ("r.code", risk_code),
        ("c.status", status),
    )


@mutation
def test_control(
    db: Database,
    actor: str,
    code: str,
    result: str,
    tested_on: str,
    next_test_due_on: str | None = None,
) -> Row:
    control = get_control(db, code)
    if control["status"] == "retired":
        raise StateError(f"control {code} is retired; it cannot be tested")
    result = v.require_choice(result, CONTROL_TEST_RESULTS, "test result")
    tested = v.parse_date(tested_on, "tested date")
    db.execute(
        "UPDATE risk_controls SET status = 'active', last_tested_on = ?, last_test_result = ?,"
        " test_due_on = COALESCE(?, test_due_on) WHERE id = ?",
        (
            tested.isoformat(),
            result,
            v.parse_date(next_test_due_on, "next test due").isoformat()
            if next_test_due_on
            else None,
            control["id"],
        ),
    )
    db.audit(
        actor,
        "risk.control_test",
        "risk_control",
        int(control["id"]),
        {"code": code, "result": result},
    )
    return get_control(db, code)


@mutation
def retire_control(db: Database, actor: str, code: str) -> Row:
    control = get_control(db, code)
    if control["status"] == "retired":
        raise StateError(f"control {code} is already retired")
    db.execute("UPDATE risk_controls SET status = 'retired' WHERE id = ?", (control["id"],))
    db.audit(actor, "risk.control_retire", "risk_control", int(control["id"]), {"code": code})
    return get_control(db, code)


@mutation
def review_risk(
    db: Database,
    actor: str,
    code: str,
    risk_code: str,
    reviewed_on: str,
    outcome: str,
    next_review_on: str,
    notes: str = "",
) -> Row:
    """Record a review, snapshotting current scores and moving the due date."""
    code = v.require_code(code, "review code")
    risk = get_risk(db, risk_code)
    if risk["status"] == "closed":
        raise StateError(f"risk {risk_code} is closed; it cannot be reviewed")
    reviewed = v.parse_date(reviewed_on, "reviewed date")
    next_due = v.parse_date(next_review_on, "next review date")
    if next_due <= reviewed:
        raise ConflictError("next review date must be after the review date")
    ensure_new_code(db, "risk_reviews", code, "review")
    cursor = db.execute(
        "INSERT INTO risk_reviews (code, risk_id, reviewed_on, reviewer, inherent_score,"
        " residual_score, outcome, notes, next_review_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            risk["id"],
            reviewed.isoformat(),
            actor,
            risk["inherent_score"],
            risk["residual_score"],
            v.require_choice(outcome, REVIEW_OUTCOMES, "outcome"),
            v.optional_text(notes, "notes", 2000),
            next_due.isoformat(),
            utc_now(),
        ),
    )
    db.execute(
        "UPDATE risk_entries SET last_reviewed_on = ?, review_due_on = ? WHERE id = ?",
        (reviewed.isoformat(), next_due.isoformat(), risk["id"]),
    )
    db.audit(
        actor,
        "risk.review",
        "risk_review",
        int(cursor.lastrowid or 0),
        {"code": code, "risk": risk_code, "outcome": outcome},
    )
    return get_review(db, code)


def get_review(db: Database, code: str) -> Row:
    return fetch_by_code(
        db,
        "SELECT rv.*, r.code AS risk_code FROM risk_reviews rv"
        " JOIN risk_entries r ON r.id = rv.risk_id WHERE rv.code = ?",
        code,
        "review",
        "review code",
    )


def list_reviews(db: Database, risk_code: str | None = None, limit: int = 500) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    where, params = optional_where(("r.code", risk_code))
    return db.query(
        "SELECT rv.*, r.code AS risk_code FROM risk_reviews rv"  # noqa: S608
        f" JOIN risk_entries r ON r.id = rv.risk_id{where}"
        " ORDER BY rv.reviewed_on DESC, rv.code LIMIT ?",
        (*params, limit),
    )
