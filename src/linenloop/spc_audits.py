"""Supplier quality audits, scored section by section.

The overall score is earned over possible points in basis
points, graded A-D, but findings cap the grade -- a critical
finding means no better than C however tidy the paperwork,
three or more mean D. Closing an audit is a second-person act
and, when the grade or findings demand it, requires a
corrective action on record. Supplier references are coded
strings, as elsewhere in the round, so audits stand
independent of purchasing records; the periodic scorecard
counterpart lives in :mod:`linenloop.spc_scorecards`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select, move_status
from linenloop.spc_common import (
    grade_for_bps,
    insert_child_row,
    ratio_bps,
    require_count,
    require_second_person,
    stamp,
    supplier_code,
)

AUDIT_KINDS = ("process", "system", "product")
AUDIT_STATUSES = ("planned", "conducted", "closed", "cancelled")
_AUDIT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("conducted", "closed", "cancelled"),
    "conducted": ("closed", "cancelled"),
    "closed": (),
    "cancelled": (),
}
_AUDIT_SELECT = "SELECT x.* FROM spc_supplier_audits x"


def audit_grade(score_bps: int, critical_count: int) -> str:
    """Grade bands, capped by critical findings."""
    grade = grade_for_bps(score_bps)
    if critical_count >= 3:
        return "D"
    if critical_count >= 1 and grade in ("A", "B"):
        return "C"
    return grade


@mutation
def add_audit(
    db: Database,
    actor: str,
    code: str,
    supplier: str,
    audit_kind: str,
    auditor: str,
    audited_on: str,
) -> Row:
    code = v.require_code(code, "audit code")
    create_coded(
        db,
        actor,
        "spc_supplier_audits",
        "spc_supplier_audit",
        "supplier audit",
        {
            "code": code,
            "supplier_code": supplier_code(supplier),
            "audit_kind": v.require_choice(audit_kind, AUDIT_KINDS, "audit kind"),
            "auditor": v.require_text(auditor, "auditor"),
            "audited_on": v.parse_date(audited_on, "audited on").isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _AUDIT_SELECT, code, "supplier audit")


def audit_detail(db: Database, code: str) -> Row:
    """One audit with its section scores nested."""
    record = get_audit(db, code)
    sections = db.query(
        "SELECT * FROM spc_audit_sections WHERE audit_id = ? ORDER BY section",
        (record["id"],),
    )
    return {**record, "sections": sections}


def list_audits(
    db: Database,
    supplier: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, AUDIT_STATUSES)
    return list_select(
        db,
        _AUDIT_SELECT,
        "x.audited_on, x.code",
        limit,
        ("x.supplier_code", supplier or None),
        ("x.status", cleaned),
    )


def _rescore(db: Database, audit_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(earned_points), 0) AS earned,"
        " COALESCE(SUM(possible_points), 0) AS possible"
        " FROM spc_audit_sections WHERE audit_id = ?",
        (audit_id,),
    )
    earned = int(row["earned"]) if row else 0
    possible = int(row["possible"]) if row else 0
    score = ratio_bps(earned, possible)
    db.execute("UPDATE spc_supplier_audits SET score_bps = ? WHERE id = ?", (score, audit_id))
    return score


@mutation
def add_audit_section(
    db: Database, actor: str, code: str, section: str, earned: int, possible: int
) -> Row:
    """Score one audit section; the overall score follows exactly."""
    record = get_audit(db, code)
    if record["status"] not in ("planned", "conducted"):
        raise StateError(f"audit {code} is {record['status']}; sections are closed")
    possible = require_count(possible, "possible points", 1)
    earned = require_count(earned, "earned points", 0, possible)
    name = v.require_text(section, "section", 80)
    existing = db.query_one(
        "SELECT id FROM spc_audit_sections WHERE audit_id = ? AND section = ?",
        (record["id"], name),
    )
    if existing:
        raise ConflictError(f"audit {code} already scores section {name!r}")
    insert_child_row(
        db,
        "spc_audit_sections",
        {
            "audit_id": int(record["id"]),
            "section": name,
            "earned_points": earned,
            "possible_points": possible,
        },
    )
    _rescore(db, int(record["id"]))
    if record["status"] == "planned":
        move_status(
            db,
            actor,
            "spc_supplier_audits",
            "spc_supplier_audit",
            "supplier audit",
            record,
            "conducted",
            _AUDIT_TRANSITIONS,
        )
    else:
        audit_row(
            db,
            actor,
            "spc_supplier_audit.section",
            "spc_supplier_audit",
            int(record["id"]),
            {"code": code, "section": name},
        )
    return audit_detail(db, code)


@mutation
def close_audit(
    db: Database,
    actor: str,
    code: str,
    on: str,
    critical_count: int = 0,
    major_count: int = 0,
    minor_count: int = 0,
    corrective_action: str = "",
) -> Row:
    """Close an audit with its findings; second person only."""
    day = v.parse_date(on, "closed on").isoformat()
    record = get_audit(db, code)
    if record["status"] not in ("planned", "conducted"):
        raise StateError(f"audit {code} is {record['status']}; it cannot be closed")
    require_second_person(actor, str(record["created_by"]), f"audit {code} closure")
    sections = db.query_one(
        "SELECT COUNT(*) AS n FROM spc_audit_sections WHERE audit_id = ?",
        (record["id"],),
    )
    if not sections or int(sections["n"]) == 0:
        raise StateError(f"audit {code} has no scored sections; there is nothing to close")
    critical = require_count(critical_count, "critical findings")
    major = require_count(major_count, "major findings")
    minor = require_count(minor_count, "minor findings")
    score = _rescore(db, int(record["id"]))
    grade = audit_grade(score, critical)
    action = corrective_action.strip()
    if (critical > 0 or grade in ("C", "D")) and not action:
        raise ValidationError(
            f"audit {code} grades {grade} with {critical} critical finding(s);"
            " closing needs a corrective action"
        )
    fresh = get_audit(db, code)
    move_status(
        db,
        actor,
        "spc_supplier_audits",
        "spc_supplier_audit",
        "supplier audit",
        fresh,
        "closed",
        _AUDIT_TRANSITIONS,
        extra={
            "grade": grade,
            "critical_count": critical,
            "major_count": major,
            "minor_count": minor,
            "corrective_action": action,
            "closed_by": actor,
            "closed_on": day,
        },
    )
    return get_audit(db, code)
