"""Cleanroom classifications: grades with integer particle limits.

A grade is one class in one system (EU GMP grade A-D, ISO 14644
class 5-9 in practice; the label is free text so a site can record
exactly what its classification certificate says) with the limits
that define it: particles per cubic metre at 0.5 and 5.0 micrometres
and a microbial limit in CFU, all whole counts. The 5.0 limit may
not exceed the 0.5 limit -- larger particles are a subset, so a
grade claiming otherwise is a drafting error refused at creation.
Two live grades may not claim the same system and class label, so
"the grade B limits" is unambiguous. Retiring a grade with live
programmes is refused; programmes must move first.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.pharma_common import (
    GRADE_SYSTEMS,
    create_row,
    fetch_coded,
    list_rows,
    move_row_status,
    ratio_bps,
    require_count,
    stamp,
)

GRADE_STATUSES = ("draft", "active", "retired")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
_SELECT = "SELECT x.* FROM pharma_cleanroom_grades x"


def _refuse_duplicate_class(
    db: Database, system: str, class_label: str, exclude_id: int = 0
) -> None:
    row = db.query_one(
        "SELECT code FROM pharma_cleanroom_grades"
        " WHERE status <> 'retired' AND system = ? AND class_label = ? AND id <> ?",
        (system, class_label, exclude_id),
    )
    if row:
        raise ConflictError(
            f"grade {row['code']} already defines {system} class {class_label};"
            " live grades for one class may not duplicate"
        )


@mutation
def add_grade(
    db: Database,
    actor: str,
    code: str,
    name: str,
    system: str,
    class_label: str,
    particle_05_limit: int,
    particle_5_limit: int,
    microbial_limit_cfu: int,
    air_changes_per_hour: int = 0,
) -> Row:
    code = v.require_code(code, "grade code")
    system = v.require_choice(system, GRADE_SYSTEMS, "grade system")
    label = v.require_text(class_label, "class label", 20)
    limit_05 = require_count(particle_05_limit, "particle 0.5um limit", 1)
    limit_5 = require_count(particle_5_limit, "particle 5.0um limit", 0)
    if limit_5 > limit_05:
        raise ValidationError(
            f"particle 5.0um limit {limit_5} exceeds 0.5um limit {limit_05};"
            " larger particles are a subset of smaller ones"
        )
    microbial = require_count(microbial_limit_cfu, "microbial limit cfu", 0)
    air_changes = require_count(air_changes_per_hour, "air changes per hour", 0, 1000)
    _refuse_duplicate_class(db, system, label)
    create_row(
        db,
        actor,
        "pharma_cleanroom_grades",
        "pharma_grade",
        "grade",
        {
            "code": code,
            "name": v.require_text(name, "name"),
            "system": system,
            "class_label": label,
            "particle_05_limit": limit_05,
            "particle_5_limit": limit_5,
            "microbial_limit_cfu": microbial,
            "air_changes_per_hour": air_changes,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_grade(db, code)


def get_grade(db: Database, code: str) -> Row:
    return fetch_coded(db, _SELECT, code, "grade")


def list_grades(
    db: Database, status: str | None = None, system: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, GRADE_STATUSES)
    cleaned_system = v.require_choice(system, GRADE_SYSTEMS, "grade system") if system else None
    return list_rows(
        db,
        _SELECT,
        "x.system, x.class_label, x.code",
        limit,
        ("x.status", cleaned),
        ("x.system", cleaned_system),
    )


@mutation
def set_grade_status(db: Database, actor: str, code: str, status: str) -> Row:
    grade = get_grade(db, code)
    if status.strip().lower() == "active":
        _refuse_duplicate_class(
            db, str(grade["system"]), str(grade["class_label"]), int(grade["id"])
        )
    if status.strip().lower() == "retired":
        live = db.query_one(
            "SELECT COUNT(*) AS n FROM pharma_programmes"
            " WHERE grade_id = ? AND status IN ('draft', 'active', 'suspended')",
            (grade["id"],),
        )
        if live and int(live["n"]):
            raise ConflictError(
                f"grade {code} still has {live['n']} live programme(s);"
                " retire or move them before retiring the grade"
            )
    move_row_status(
        db,
        actor,
        "pharma_cleanroom_grades",
        "pharma_grade",
        "grade",
        grade,
        status,
        _TRANSITIONS,
    )
    return get_grade(db, code)


def particle_headroom(grade: Row, measured_05: int, measured_5: int) -> dict[str, object]:
    """Measured counts against a grade's limits, exact bps headroom.

    A count at or below its limit passes; headroom is the unused
    share of the limit in basis points (negative when over).
    """
    count_05 = require_count(measured_05, "measured 0.5um count", 0)
    count_5 = require_count(measured_5, "measured 5.0um count", 0)
    limit_05, limit_5 = int(grade["particle_05_limit"]), int(grade["particle_5_limit"])
    return {
        "grade_code": grade["code"],
        "within_limits": count_05 <= limit_05 and count_5 <= limit_5,
        "headroom_05_bps": 10_000 - ratio_bps(count_05, limit_05),
        "headroom_5_bps": 10_000 - ratio_bps(count_5, limit_5) if limit_5 else 10_000,
    }
