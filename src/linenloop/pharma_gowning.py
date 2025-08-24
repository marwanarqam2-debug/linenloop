"""Gowning qualification per synthetic operator code.

Qualification is earned, not declared: an operator code qualifies
for a programme's grade after ``required_passes`` consecutive passing
gowning attempts (three by default, the usual GMP pattern), each
attempt assessed by someone other than the operator. A failure
resets the consecutive count to zero -- the attempts remain on
record, so a qualification shows the road to it. Qualification
expires on a stated date; a later attempt after expiry starts the
count again rather than silently extending it. Revocation is
immediate and terminal for that record; re-qualification is a new
record, so history is never rewritten.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.pharma_common import (
    audit_row,
    create_row,
    fetch_coded,
    insert_audited_child,
    list_rows,
    move_row_status,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.pharma_programmes import get_programme

QUALIFICATION_STATUSES = ("pending", "qualified", "expired", "revoked")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("revoked",),
    "qualified": ("expired", "revoked"),
    "expired": ("revoked",),
    "revoked": (),
}
_SELECT = (
    "SELECT x.*, pr.code AS programme_code, g.code AS grade_code"
    " FROM pharma_gowning_qualifications x"
    " JOIN pharma_programmes pr ON pr.id = x.programme_id"
    " JOIN pharma_cleanroom_grades g ON g.id = x.grade_id"
)


@mutation
def add_qualification(
    db: Database,
    actor: str,
    code: str,
    operator_code: str,
    programme_code: str,
    required_passes: int = 3,
) -> Row:
    code = v.require_code(code, "qualification code")
    operator = v.require_code(operator_code, "operator code")
    required = require_count(required_passes, "required passes", 1, 20)
    programme = get_programme(db, programme_code)
    live = db.query_one(
        "SELECT code FROM pharma_gowning_qualifications"
        " WHERE operator_code = ? AND programme_id = ?"
        " AND status IN ('pending', 'qualified')",
        (operator, programme["id"]),
    )
    if live:
        raise ConflictError(
            f"operator {operator} already has live qualification {live['code']}"
            f" for programme {programme_code}"
        )
    create_row(
        db,
        actor,
        "pharma_gowning_qualifications",
        "pharma_qualification",
        "qualification",
        {
            "code": code,
            "operator_code": operator,
            "programme_id": int(programme["id"]),
            "grade_id": int(programme["grade_id"]),
            "required_passes": required,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_qualification(db, code)


def get_qualification(db: Database, code: str) -> Row:
    row = fetch_coded(db, _SELECT, code, "qualification")
    row["attempts"] = db.query(
        "SELECT * FROM pharma_gowning_attempts WHERE qualification_id = ?"
        " ORDER BY attempted_on, id",
        (row["id"],),
    )
    return row


def list_qualifications(
    db: Database,
    status: str | None = None,
    operator_code: str | None = None,
    programme_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, QUALIFICATION_STATUSES)
    return list_rows(
        db,
        _SELECT,
        "x.operator_code, x.code",
        limit,
        ("x.status", cleaned),
        ("x.operator_code", operator_code or None),
        ("pr.code", programme_code or None),
    )


@mutation
def record_attempt(
    db: Database,
    actor: str,
    code: str,
    attempted_on: str,
    result: str,
    assessor_code: str,
    particle_count: int = 0,
    validity_days: int = 365,
) -> Row:
    """One assessed gowning attempt; a pass streak earns qualification."""
    qualification = get_qualification(db, code)
    if str(qualification["status"]) in ("revoked",):
        raise ConflictError(f"qualification {code} is revoked; start a new record")
    day = v.parse_date(attempted_on, "attempted on")
    outcome = v.require_choice(result, ("pass", "fail"), "attempt result")
    assessor = v.require_code(assessor_code, "assessor code")
    require_second_person(assessor, str(qualification["operator_code"]), "gowning assessment")
    particles = require_count(particle_count, "particle count", 0)
    validity = require_count(validity_days, "validity days", 1, 3650)
    insert_audited_child(
        db,
        actor,
        "pharma_gowning_attempts",
        "pharma_qualification",
        "pharma_qualification.attempt",
        int(qualification["id"]),
        {
            "qualification_id": int(qualification["id"]),
            "attempted_on": day.isoformat(),
            "result": outcome,
            "particle_count": particles,
            "assessor_code": assessor,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "result": outcome, "assessor_code": assessor},
    )
    expired = (
        str(qualification["status"]) == "qualified"
        and bool(qualification["expires_on"])
        and day.isoformat() > str(qualification["expires_on"])
    )
    streak = int(qualification["consecutive_passes"])
    if expired:
        streak = 0
    streak = streak + 1 if outcome == "pass" else 0
    required = int(qualification["required_passes"])
    qualified = streak >= required
    status = "qualified" if qualified else "pending"
    qualified_on = day.isoformat() if qualified else ""
    expires_on = v.date_text(v.add_days(day, validity)) if qualified else ""
    db.execute(
        "UPDATE pharma_gowning_qualifications SET consecutive_passes = ?,"
        " attempt_count = attempt_count + 1, status = ?, qualified_on = ?,"
        " expires_on = ? WHERE id = ?",
        (streak, status, qualified_on, expires_on, qualification["id"]),
    )
    audit_row(
        db,
        actor,
        "pharma_qualification.progress",
        "pharma_qualification",
        int(qualification["id"]),
        {"code": code, "consecutive_passes": streak, "status": status, "expires_on": expires_on},
    )
    return get_qualification(db, code)


@mutation
def set_qualification_status(db: Database, actor: str, code: str, status: str) -> Row:
    qualification = get_qualification(db, code)
    move_row_status(
        db,
        actor,
        "pharma_gowning_qualifications",
        "pharma_qualification",
        "qualification",
        qualification,
        status,
        _TRANSITIONS,
    )
    return get_qualification(db, code)


def operator_qualified(
    db: Database, operator_code: str, programme_code: str, on_date: str
) -> dict[str, object]:
    """May this operator gown for this programme on this date?"""
    operator = v.require_code(operator_code, "operator code")
    day = v.parse_date(on_date, "on date")
    programme = get_programme(db, programme_code)
    row = db.query_one(
        "SELECT code, status, expires_on, consecutive_passes, required_passes"
        " FROM pharma_gowning_qualifications"
        " WHERE operator_code = ? AND programme_id = ?"
        " ORDER BY id DESC LIMIT 1",
        (operator, programme["id"]),
    )
    if row is None:
        return {
            "operator_code": operator,
            "programme_code": programme_code,
            "qualified": False,
            "reason": "no qualification record",
            "qualification_code": "",
            "expires_on": "",
        }
    qualified = (
        str(row["status"]) == "qualified"
        and bool(row["expires_on"])
        and day.isoformat() <= str(row["expires_on"])
    )
    if qualified:
        reason = "qualified and in date"
    elif str(row["status"]) == "qualified":
        reason = f"qualification expired on {row['expires_on']}"
    elif str(row["status"]) == "pending":
        reason = (
            f"{row['consecutive_passes']} of {row['required_passes']} consecutive passes recorded"
        )
    else:
        reason = f"qualification is {row['status']}"
    return {
        "operator_code": operator,
        "programme_code": programme_code,
        "qualified": qualified,
        "reason": reason,
        "qualification_code": row["code"],
        "expires_on": row["expires_on"],
    }
