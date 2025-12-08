"""Hygiene audit checks against a programme's pass threshold.

An audit records both counts behind the score -- checks passed of
checks total -- and derives the score in basis points with one
rounding. The programme's threshold is snapshotted onto the audit
so tightening a programme never rewrites a past verdict. A pass is
``recorded`` and closes routinely; a fail lands in ``corrective``
with a due date and can only be closed by a second person against
the auditor, with a note saying what changed -- the person who
found the failure does not sign off their own corrective action.
One audit per programme per day.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.agri_common import (
    ratio_bps,
    require_count,
    require_second_person,
    stamp,
)
from linenloop.agri_hygiene import get_programme
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    check_transition,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
)

AUDIT_STATUSES = ("recorded", "corrective", "closed")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "recorded": ("closed",),
    "corrective": ("closed",),
    "closed": (),
}

_SELECT = (
    "SELECT x.*, p.code AS programme_code, p.zone_kind AS zone_kind,"
    " s.code AS site_code FROM agri_hygiene_audits x"
    " JOIN agri_hygiene_programmes p ON p.id = x.programme_id"
    " JOIN agri_sites s ON s.id = p.site_id"
)


@mutation
def record_audit(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    audited_on: str,
    checks_total: int,
    checks_passed: int,
    corrective_due_on: str = "",
) -> Row:
    code = v.require_code(code, "hygiene audit code")
    day = v.parse_date(audited_on, "audited on")
    total = require_count(checks_total, "checks total", 1)
    passed = require_count(checks_passed, "checks passed")
    if passed > total:
        raise ValidationError(f"checks passed {passed} exceeds checks total {total}")
    programme = get_programme(db, programme_code)
    require_active_row(programme, "hygiene programme", programme_code)
    if not str(programme["starts_on"]) <= day.isoformat() <= str(programme["ends_on"]):
        raise ValidationError(
            f"audit date {day} sits outside programme {programme_code} term"
            f" {programme['starts_on']}..{programme['ends_on']}"
        )
    same_day = db.query_one(
        "SELECT code FROM agri_hygiene_audits WHERE programme_id = ? AND audited_on = ?",
        (programme["id"], day.isoformat()),
    )
    if same_day:
        raise ConflictError(
            f"programme {programme_code} already has audit {same_day['code']} on {day}"
        )
    score = ratio_bps(passed, total)
    threshold = int(programme["pass_threshold_bps"])
    result = "pass" if score >= threshold else "fail"
    due = ""
    if result == "fail":
        if not corrective_due_on:
            raise ValidationError(
                "a failed audit needs a corrective due date (--corrective-due-on)"
            )
        due_date = v.parse_date(corrective_due_on, "corrective due on")
        if due_date < day:
            raise ValidationError("corrective due date is before the audit date")
        due = due_date.isoformat()
    elif corrective_due_on:
        raise ValidationError("a passed audit takes no corrective due date")
    create_coded(
        db,
        actor,
        "agri_hygiene_audits",
        "agri_hygiene_audit",
        "hygiene audit",
        {
            "code": code,
            "programme_id": int(programme["id"]),
            "audited_on": day.isoformat(),
            "auditor": actor,
            "checks_total": total,
            "checks_passed": passed,
            "score_bps": score,
            "threshold_bps": threshold,
            "result": result,
            "status": "recorded" if result == "pass" else "corrective",
            "corrective_due_on": due,
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "programme_code": programme_code, "score_bps": score, "result": result},
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "hygiene audit")


def list_audits(
    db: Database,
    programme_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, AUDIT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.audited_on, x.code",
        limit,
        ("p.code", programme_code or None),
        ("x.status", cleaned),
    )


@mutation
def close_audit(db: Database, actor: str, code: str, on: str, note: str = "") -> Row:
    day = v.parse_date(on, "closed on").isoformat()
    audit = get_audit(db, code)
    check_transition(str(audit["status"]), "closed", _TRANSITIONS, "hygiene audit", code)
    if audit["result"] == "fail":
        require_second_person(actor, str(audit["auditor"]), f"audit {code} corrective close")
        if not note.strip():
            raise ValidationError(f"closing failed audit {code} needs a note saying what changed")
        if day < str(audit["audited_on"]):
            raise StateError(f"audit {code} cannot close before it was audited")
    move_status(
        db,
        actor,
        "agri_hygiene_audits",
        "agri_hygiene_audit",
        "hygiene audit",
        audit,
        "closed",
        _TRANSITIONS,
        extra={
            "closed_on": day,
            "closed_by": actor,
            "close_note": v.optional_text(note, "close note"),
        },
    )
    return get_audit(db, code)
