"""Training and certification: courses, completions and expiry.

A course declares which roles must hold it and how long a pass stays
valid. A completion computes its own expiry from the course validity so
the date cannot be typed inconsistently; a course with no validity is a
once-and-for-all induction. Compliance questions -- who is expired, who
never took it, may this person work this role on this day -- are answered
from the latest passing record per person and course, never from a
hand-maintained flag.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import NotFoundError, StateError, ValidationError
from linenloop.records import ensure_new_code, fetch_by_code
from linenloop.staff import STAFF_ROLES, get_staff

RESULTS = ("pass", "fail")
COURSE_STATUSES = ("active", "retired")


def _parse_roles(value: str) -> str:
    roles = [part.strip().lower() for part in value.split(",") if part.strip()]
    for role in roles:
        v.require_choice(role, STAFF_ROLES, "required role")
    if len(set(roles)) != len(roles):
        raise ValidationError("required roles must not repeat a role")
    return ",".join(sorted(roles))


@mutation
def add_course(
    db: Database,
    actor: str,
    code: str,
    name: str,
    validity_days: int | None = None,
    required_roles: str = "",
) -> Row:
    code = v.require_code(code, "course code")
    if validity_days is not None:
        v.require_int(validity_days, "validity days", 1, 36500)
    ensure_new_code(db, "training_courses", code, "course")
    cursor = db.execute(
        "INSERT INTO training_courses (code, name, validity_days, required_roles, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            validity_days,
            _parse_roles(required_roles),
            utc_now(),
        ),
    )
    course_id = int(cursor.lastrowid or 0)
    db.audit(actor, "training.course_add", "training_course", course_id, {"code": code})
    return get_course(db, code)


def get_course(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM training_courses WHERE code = ?", code, "course", "course code"
    )


def list_courses(db: Database, status: str | None = None) -> list[Row]:
    if status is not None:
        status = v.require_choice(status, COURSE_STATUSES, "status")
    return db.query(
        "SELECT c.*, COUNT(r.id) AS records,"
        " COUNT(DISTINCT CASE WHEN r.result = 'pass' THEN r.staff_id END) AS holders"
        " FROM training_courses c LEFT JOIN training_records r ON r.course_id = c.id"
        " WHERE (? IS NULL OR c.status = ?) GROUP BY c.id ORDER BY c.code",
        (status, status),
    )


@mutation
def retire_course(db: Database, actor: str, code: str) -> Row:
    course = get_course(db, code)
    if course["status"] == "retired":
        raise StateError(f"course {code} is already retired")
    db.execute("UPDATE training_courses SET status = 'retired' WHERE id = ?", (course["id"],))
    db.audit(actor, "training.course_retire", "training_course", int(course["id"]), {"code": code})
    return get_course(db, code)


@mutation
def record_training(
    db: Database,
    actor: str,
    staff_code: str,
    course_code: str,
    completed_on: str,
    assessor: str = "",
    result: str = "pass",
) -> Row:
    member = get_staff(db, staff_code)
    if member["status"] == "left":
        raise StateError(f"{staff_code} has left; training cannot be recorded for them")
    course = get_course(db, course_code)
    if course["status"] != "active":
        raise StateError(f"course {course_code} is retired; completions are closed")
    completed = v.parse_date(completed_on, "completion date")
    if member["started_on"] and completed.isoformat() < str(member["started_on"]):
        raise ValidationError("completion date is before the staff member started")
    result = v.require_choice(result, RESULTS, "result")
    expires: str | None = None
    if result == "pass" and course["validity_days"] is not None:
        expires = (completed + timedelta(days=int(course["validity_days"]))).isoformat()
    cursor = db.execute(
        "INSERT INTO training_records (staff_id, course_id, completed_on, expires_on,"
        " assessor, result, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            member["id"],
            course["id"],
            completed.isoformat(),
            expires,
            v.optional_text(assessor, "assessor", 100),
            result,
            utc_now(),
        ),
    )
    record_id = int(cursor.lastrowid or 0)
    db.audit(
        actor,
        "training.record",
        "training_record",
        record_id,
        {"staff": staff_code, "course": course_code, "result": result},
    )
    return get_record(db, record_id)


def get_record(db: Database, record_id: int) -> Row:
    row = db.query_one(
        "SELECT r.*, s.code AS staff_code, c.code AS course_code, c.name AS course_name"
        " FROM training_records r JOIN staff s ON s.id = r.staff_id"
        " JOIN training_courses c ON c.id = r.course_id WHERE r.id = ?",
        (record_id,),
    )
    if row is None:
        raise NotFoundError(f"no such training record: {record_id}")
    return row


def list_records(
    db: Database, staff_code: str | None = None, course_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        "SELECT r.*, s.code AS staff_code, c.code AS course_code"
        " FROM training_records r JOIN staff s ON s.id = r.staff_id"
        " JOIN training_courses c ON c.id = r.course_id"
        " WHERE (? IS NULL OR s.code = ?) AND (? IS NULL OR c.code = ?)"
        " ORDER BY r.completed_on DESC, r.id DESC LIMIT ?",
        (staff_code, staff_code, course_code, course_code, limit),
    )


def latest_pass(db: Database, staff_id: int, course_id: int) -> Row | None:
    return db.query_one(
        "SELECT * FROM training_records WHERE staff_id = ? AND course_id = ?"
        " AND result = 'pass' ORDER BY completed_on DESC, id DESC LIMIT 1",
        (staff_id, course_id),
    )


def required_courses(db: Database, role: str) -> list[Row]:
    role = v.require_choice(role, STAFF_ROLES, "role")
    courses = db.query(
        "SELECT * FROM training_courses WHERE status = 'active' AND required_roles != ''"
        " ORDER BY code"
    )
    return [c for c in courses if role in str(c["required_roles"]).split(",")]


def training_problems(db: Database, member: Row, role: str, on: date) -> list[str]:
    """Required courses ``member`` does not currently hold for ``role``."""
    problems: list[str] = []
    for course in required_courses(db, role):
        record = latest_pass(db, int(member["id"]), int(course["id"]))
        if record is None:
            problems.append(f"missing required training {course['code']}")
        elif record["expires_on"] and str(record["expires_on"]) < on.isoformat():
            problems.append(f"training {course['code']} expired on {record['expires_on']}")
        elif str(record["completed_on"]) > on.isoformat():
            problems.append(f"training {course['code']} not yet completed on {on.isoformat()}")
    return problems
