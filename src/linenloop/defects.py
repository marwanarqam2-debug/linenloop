"""Defect codes: the vocabulary inspectors record against a lot.

A closed, coded vocabulary is what makes Pareto analysis possible --
free-text "stained-ish" cannot be counted. Severity drives disposition:
any critical defect rejects the lot outright regardless of the sample
count, because a needle in a hospital sheet is not a statistical event.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import StateError
from linenloop.records import ensure_new_code, fetch_by_code, optional_where

DEFECT_CATEGORIES = (
    "stain",
    "tear",
    "seam",
    "discolouration",
    "odour",
    "foreign_object",
    "finish",
    "count",
    "other",
)
DEFECT_SEVERITIES = ("critical", "major", "minor")
DEFECT_STATUSES = ("active", "retired")


@mutation
def add_defect_code(
    db: Database, actor: str, code: str, name: str, category: str, severity: str = "major"
) -> Row:
    code = v.require_code(code, "defect code")
    ensure_new_code(db, "defect_codes", code, "defect code")
    cursor = db.execute(
        "INSERT INTO defect_codes (code, name, category, severity, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        (
            code,
            v.require_text(name, "name"),
            v.require_choice(category, DEFECT_CATEGORIES, "category"),
            v.require_choice(severity, DEFECT_SEVERITIES, "severity"),
            utc_now(),
        ),
    )
    defect_id = int(cursor.lastrowid or 0)
    db.audit(actor, "defect.add", "defect_code", defect_id, {"code": code})
    return get_defect_code(db, code)


def get_defect_code(db: Database, code: str) -> Row:
    return fetch_by_code(
        db, "SELECT * FROM defect_codes WHERE code = ?", code, "defect code", "defect code"
    )


def list_defect_codes(
    db: Database, category: str | None = None, status: str | None = None
) -> list[Row]:
    if category is not None:
        category = v.require_choice(category, DEFECT_CATEGORIES, "category")
    if status is not None:
        status = v.require_choice(status, DEFECT_STATUSES, "status")
    where, params = optional_where(("d.category", category), ("d.status", status))
    return db.query(
        "SELECT d.*, COALESCE(SUM(x.quantity), 0) AS recorded_quantity,"  # noqa: S608
        " COUNT(DISTINCT x.inspection_id) AS inspections"
        " FROM defect_codes d LEFT JOIN inspection_defects x ON x.defect_code_id = d.id"
        f"{where} GROUP BY d.id ORDER BY d.category, d.code",
        params,
    )


@mutation
def retire_defect_code(db: Database, actor: str, code: str) -> Row:
    defect = get_defect_code(db, code)
    if defect["status"] == "retired":
        raise StateError(f"defect code {code} is already retired")
    db.execute("UPDATE defect_codes SET status = 'retired' WHERE id = ?", (defect["id"],))
    db.audit(actor, "defect.retire", "defect_code", int(defect["id"]), {"code": code})
    return get_defect_code(db, code)


def require_active_defect(db: Database, code: str) -> Row:
    defect = get_defect_code(db, code)
    if defect["status"] != "active":
        raise StateError(f"defect code {code} is retired; new inspections cannot record it")
    return defect
