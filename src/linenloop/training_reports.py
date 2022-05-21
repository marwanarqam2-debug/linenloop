"""Training compliance reporting: who is current, expiring or missing.

The matrix is computed set-wise: one query for active staff, one for the
active required courses, one for every latest pass, then the cross
product in memory. That keeps the report honest at headcounts where a
query per person per course would be the N+1 the codebase forbids.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row


def _latest_passes(db: Database) -> dict[tuple[int, int], Row]:
    rows = db.query(
        "SELECT r.staff_id, r.course_id, r.completed_on, r.expires_on"
        " FROM training_records r WHERE r.result = 'pass'"
        " AND r.id = (SELECT r2.id FROM training_records r2"
        "   WHERE r2.staff_id = r.staff_id AND r2.course_id = r.course_id"
        "   AND r2.result = 'pass'"
        "   ORDER BY r2.completed_on DESC, r2.id DESC LIMIT 1)"
    )
    return {(int(r["staff_id"]), int(r["course_id"])): r for r in rows}


def compliance_matrix(db: Database, as_of: str, plant_code: str | None = None) -> list[Row]:
    """One row per active member per course their role requires."""
    on = v.parse_date(as_of, "as-of date")
    people = db.query(
        "SELECT s.id, s.code, s.name, s.role, p.code AS plant_code FROM staff s"
        " LEFT JOIN plants p ON p.id = s.plant_id"
        " WHERE s.status = 'active' AND (? IS NULL OR p.code = ?) ORDER BY s.code",
        (plant_code, plant_code),
    )
    courses = db.query(
        "SELECT * FROM training_courses WHERE status = 'active'"
        " AND required_roles != '' ORDER BY code"
    )
    passes = _latest_passes(db)
    matrix: list[Row] = []
    for person in people:
        for course in courses:
            if str(person["role"]) not in str(course["required_roles"]).split(","):
                continue
            record = passes.get((int(person["id"]), int(course["id"])))
            if record is None:
                state, expires = "missing", None
            elif record["expires_on"] and str(record["expires_on"]) < on.isoformat():
                state, expires = "expired", str(record["expires_on"])
            else:
                state = "current"
                expires = str(record["expires_on"]) if record["expires_on"] else None
            matrix.append(
                {
                    "staff_code": person["code"],
                    "staff_name": person["name"],
                    "role": person["role"],
                    "plant_code": person["plant_code"] or "-",
                    "course_code": course["code"],
                    "state": state,
                    "expires_on": expires,
                }
            )
    return matrix


def compliance_summary(db: Database, as_of: str) -> list[Row]:
    """Current / expired / missing counts per plant from the matrix."""
    totals: dict[str, dict[str, int]] = {}
    for row in compliance_matrix(db, as_of):
        bucket = totals.setdefault(
            str(row["plant_code"]), {"current": 0, "expired": 0, "missing": 0}
        )
        bucket[str(row["state"])] += 1
    return [
        {
            "plant_code": plant,
            **counts,
            "requirements": sum(counts.values()),
            "compliant_percent": (
                round(100 * counts["current"] / sum(counts.values()), 1)
                if sum(counts.values())
                else 100.0
            ),
        }
        for plant, counts in sorted(totals.items())
    ]


def expiring_training(db: Database, as_of: str, within_days: int = 60) -> list[Row]:
    """Latest passes expiring inside the window (already-expired included)."""
    start = v.parse_date(as_of, "as-of date")
    v.require_int(within_days, "within days", 0, 3650)
    horizon = date.fromordinal(start.toordinal() + within_days)
    rows = db.query(
        "SELECT s.code AS staff_code, s.role, c.code AS course_code, r.expires_on"
        " FROM training_records r JOIN staff s ON s.id = r.staff_id"
        " JOIN training_courses c ON c.id = r.course_id"
        " WHERE r.result = 'pass' AND r.expires_on IS NOT NULL AND s.status = 'active'"
        " AND r.id = (SELECT r2.id FROM training_records r2"
        "   WHERE r2.staff_id = r.staff_id AND r2.course_id = r.course_id"
        "   AND r2.result = 'pass' ORDER BY r2.completed_on DESC, r2.id DESC LIMIT 1)"
        " ORDER BY r.expires_on, s.code, c.code"
    )
    result: list[Row] = []
    for row in rows:
        expires = date.fromisoformat(str(row["expires_on"]))
        if expires <= horizon:
            result.append({**row, "days_left": (expires - start).days})
    return result


def course_completion(db: Database, as_of: str) -> list[Row]:
    """Per course: people required, current, and the completion percent."""
    on = v.parse_date(as_of, "as-of date")
    matrix = compliance_matrix(db, on.isoformat())
    per_course: dict[str, dict[str, int]] = {}
    for row in matrix:
        bucket = per_course.setdefault(str(row["course_code"]), {"required": 0, "current": 0})
        bucket["required"] += 1
        if row["state"] == "current":
            bucket["current"] += 1
    return [
        {
            "course_code": code,
            **counts,
            "completion_percent": round(100 * counts["current"] / counts["required"], 1),
        }
        for code, counts in sorted(per_course.items())
    ]
