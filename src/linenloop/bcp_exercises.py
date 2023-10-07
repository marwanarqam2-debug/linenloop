"""Continuity exercises, their findings, and plan currency.

A plan that has never been exercised is a hypothesis. Exercises are
scheduled, conducted with a result and an achieved recovery time
measured against the plan's objective, and their findings are tracked
to verified closure by a second person -- the same segregation the
corrective-action module applies to incident actions. The currency
report joins review dates, last exercise and open findings so a stale
plan cannot hide behind a recent review alone.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.bcp_plans import get_plan
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    check_transition,
    ensure_new_code,
    fetch_by_code,
    list_select,
    optional_where,
)
from linenloop.risk_common import SEVERITIES, as_of_date, linked_id, optional_staff_id

EXERCISE_KINDS = ("tabletop", "functional", "full")
EXERCISE_STATUSES = ("planned", "completed", "cancelled")
EXERCISE_RESULTS = ("pass", "partial", "fail")
FINDING_STATUSES = ("open", "in_progress", "resolved", "verified", "cancelled")
_FINDING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "resolved", "cancelled"),
    "in_progress": ("resolved", "cancelled"),
    "resolved": ("verified", "in_progress"),
    "verified": (),
    "cancelled": (),
}

_EX_SELECT = (
    "SELECT e.*, b.code AS plan_code, b.rto_minutes AS plan_rto_minutes"
    " FROM bcp_exercises e JOIN bcp_plans b ON b.id = e.plan_id"
)


def _decorate_exercise(row: Row) -> Row:
    achieved = row["achieved_rto_minutes"]
    row["rto_met"] = None if achieved is None else int(achieved) <= int(row["plan_rto_minutes"])
    return row


@mutation
def schedule_exercise(
    db: Database, actor: str, code: str, plan_code: str, kind: str, scheduled_on: str
) -> Row:
    code = v.require_code(code, "exercise code")
    plan = get_plan(db, plan_code)
    if plan["status"] == "retired":
        raise StateError(f"plan {plan_code} is retired; exercises cannot be scheduled")
    ensure_new_code(db, "bcp_exercises", code, "exercise")
    cursor = db.execute(
        "INSERT INTO bcp_exercises (code, plan_id, kind, scheduled_on, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            code,
            plan["id"],
            v.require_choice(kind, EXERCISE_KINDS, "exercise kind"),
            v.parse_date(scheduled_on, "scheduled date").isoformat(),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "bcp.exercise_schedule",
        "bcp_exercise",
        int(cursor.lastrowid or 0),
        {"code": code, "plan": plan_code},
    )
    return get_exercise(db, code)


def get_exercise(db: Database, code: str) -> Row:
    return _decorate_exercise(
        fetch_by_code(db, f"{_EX_SELECT} WHERE e.code = ?", code, "exercise", "exercise code")
    )


def list_exercises(
    db: Database,
    plan_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, EXERCISE_STATUSES)
    where, params = optional_where(("b.code", plan_code), ("e.status", status))
    rows = db.query(
        f"{_EX_SELECT}{where} ORDER BY e.scheduled_on DESC, e.code LIMIT ?", (*params, limit)
    )
    return [_decorate_exercise(row) for row in rows]


@mutation
def conduct_exercise(
    db: Database,
    actor: str,
    code: str,
    conducted_on: str,
    result: str,
    participants: int = 0,
    achieved_rto_minutes: int | None = None,
    summary: str = "",
) -> Row:
    exercise = get_exercise(db, code)
    if exercise["status"] != "planned":
        raise StateError(f"exercise {code} is {exercise['status']}; it cannot be conducted")
    conducted = v.parse_date(conducted_on, "conducted date")
    v.require_int(participants, "participants", 0, 10000)
    if achieved_rto_minutes is not None:
        v.require_int(achieved_rto_minutes, "achieved recovery minutes", 0, 100000)
    result = v.require_choice(result, EXERCISE_RESULTS, "result")
    if (
        result == "pass"
        and achieved_rto_minutes is not None
        and (achieved_rto_minutes > int(exercise["plan_rto_minutes"]))
    ):
        raise ConflictError(
            f"achieved recovery {achieved_rto_minutes}m missed the plan objective"
            f" {exercise['plan_rto_minutes']}m; the result cannot be pass"
        )
    db.execute(
        "UPDATE bcp_exercises SET status = 'completed', conducted_on = ?, result = ?,"
        " participants = ?, achieved_rto_minutes = ?, summary = ? WHERE id = ?",
        (
            conducted.isoformat(),
            result,
            participants,
            achieved_rto_minutes,
            v.optional_text(summary, "summary", 2000),
            exercise["id"],
        ),
    )
    db.audit(
        actor,
        "bcp.exercise_conduct",
        "bcp_exercise",
        int(exercise["id"]),
        {"code": code, "result": result},
    )
    return get_exercise(db, code)


@mutation
def cancel_exercise(db: Database, actor: str, code: str) -> Row:
    exercise = get_exercise(db, code)
    if exercise["status"] != "planned":
        raise StateError(f"exercise {code} is {exercise['status']}; it cannot be cancelled")
    db.execute("UPDATE bcp_exercises SET status = 'cancelled' WHERE id = ?", (exercise["id"],))
    db.audit(actor, "bcp.exercise_cancel", "bcp_exercise", int(exercise["id"]), {"code": code})
    return get_exercise(db, code)


_FINDING_SELECT = (
    "SELECT f.*, e.code AS exercise_code, b.code AS plan_code, s.code AS owner_code,"
    " a.code AS corrective_action_code FROM bcp_findings f"
    " JOIN bcp_exercises e ON e.id = f.exercise_id"
    " JOIN bcp_plans b ON b.id = e.plan_id"
    " LEFT JOIN staff s ON s.id = f.owner_staff_id"
    " LEFT JOIN corrective_actions a ON a.id = f.corrective_action_id"
)


@mutation
def add_finding(
    db: Database,
    actor: str,
    code: str,
    exercise_code: str,
    severity: str,
    description: str,
    due_on: str,
    owner_code: str | None = None,
    corrective_action_code: str | None = None,
) -> Row:
    code = v.require_code(code, "finding code")
    exercise = get_exercise(db, exercise_code)
    if exercise["status"] == "cancelled":
        raise StateError(f"exercise {exercise_code} was cancelled; it has no findings")
    due = v.parse_date(due_on, "due date")
    if exercise["conducted_on"] and due.isoformat() < str(exercise["conducted_on"]):
        raise ConflictError("a finding cannot be due before the exercise was conducted")
    ensure_new_code(db, "bcp_findings", code, "exercise finding")
    cursor = db.execute(
        "INSERT INTO bcp_findings (code, exercise_id, severity, description, owner_staff_id,"
        " corrective_action_id, due_on, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            exercise["id"],
            v.require_choice(severity, SEVERITIES, "severity"),
            v.require_text(description, "description", 2000),
            optional_staff_id(db, owner_code),
            linked_id(db, "corrective_actions", corrective_action_code, "corrective action"),
            due.isoformat(),
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "bcp.finding_add",
        "bcp_finding",
        int(cursor.lastrowid or 0),
        {"code": code, "exercise": exercise_code},
    )
    return get_finding(db, code)


def get_finding(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, f"{_FINDING_SELECT} WHERE f.code = ?", code, "exercise finding", "finding code"
    )


def list_findings(
    db: Database,
    status: str | None = None,
    plan_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    status = v.check_listing(limit, status, FINDING_STATUSES)
    return list_select(
        db,
        _FINDING_SELECT,
        "f.due_on, f.code",
        limit,
        ("f.status", status),
        ("b.code", plan_code),
    )


@mutation
def set_finding_status(
    db: Database, actor: str, code: str, status: str, on: str | None = None
) -> Row:
    status = v.require_choice(status, FINDING_STATUSES, "status")
    finding = get_finding(db, code)
    check_transition(str(finding["status"]), status, _FINDING_TRANSITIONS, "finding", code)
    day = v.parse_date(on, "date").isoformat() if on else date.today().isoformat()
    if status == "resolved":
        db.execute(
            "UPDATE bcp_findings SET status = ?, resolved_on = ?, resolved_by = ? WHERE id = ?",
            (status, day, actor, finding["id"]),
        )
    elif status == "verified":
        if actor == finding["resolved_by"]:
            raise ConflictError(
                "the person who resolved a finding cannot verify it;"
                " verification needs a second person"
            )
        db.execute(
            "UPDATE bcp_findings SET status = ?, verified_by = ?, verified_on = ? WHERE id = ?",
            (status, actor, day, finding["id"]),
        )
    else:
        db.execute("UPDATE bcp_findings SET status = ? WHERE id = ?", (status, finding["id"]))
    db.audit(
        actor, "bcp.finding_status", "bcp_finding", int(finding["id"]), {"code": code, "to": status}
    )
    return get_finding(db, code)


def plan_currency(
    db: Database, as_of: str | None = None, exercise_max_age_days: int = 365
) -> list[Row]:
    """Active/draft plans with review, exercise and finding currency flags."""
    v.require_int(exercise_max_age_days, "exercise maximum age days", 1, 3650)
    day = as_of_date(as_of)
    rows = db.query(
        "SELECT b.code, b.title, b.process, b.status, b.review_due_on, b.last_reviewed_on,"
        " p.code AS plant_code,"
        " (SELECT MAX(e.conducted_on) FROM bcp_exercises e WHERE e.plan_id = b.id"
        "   AND e.status = 'completed') AS last_exercise_on,"
        " (SELECT e.result FROM bcp_exercises e WHERE e.plan_id = b.id"
        "   AND e.status = 'completed' ORDER BY e.conducted_on DESC, e.id DESC LIMIT 1)"
        "   AS last_exercise_result,"
        " (SELECT COUNT(*) FROM bcp_findings f JOIN bcp_exercises e ON e.id = f.exercise_id"
        "   WHERE e.plan_id = b.id AND f.status IN ('open', 'in_progress', 'resolved'))"
        "   AS open_findings,"
        " (SELECT COUNT(*) FROM bcp_findings f JOIN bcp_exercises e ON e.id = f.exercise_id"
        "   WHERE e.plan_id = b.id AND f.status IN ('open', 'in_progress')"
        "   AND f.due_on < ?) AS overdue_findings"
        " FROM bcp_plans b LEFT JOIN plants p ON p.id = b.plant_id"
        " WHERE b.status != 'retired' ORDER BY b.review_due_on, b.code",
        (day.isoformat(),),
    )
    for row in rows:
        review_due = date.fromisoformat(str(row["review_due_on"]))
        last = row["last_exercise_on"]
        exercise_age = (day - date.fromisoformat(str(last))).days if last else None
        row["review_overdue"] = review_due < day
        row["exercise_age_days"] = exercise_age
        row["exercise_stale"] = exercise_age is None or exercise_age > exercise_max_age_days
        row["current"] = bool(
            not row["review_overdue"]
            and not row["exercise_stale"]
            and int(row["overdue_findings"]) == 0
            and row["last_exercise_result"] != "fail"
        )
    return rows
