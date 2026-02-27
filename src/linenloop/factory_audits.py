"""Compliance audits and the plant compliance report.

An audit scores sections earned-over-possible for one regime at
one plant -- paint-shop discipline, ESD control, general workwear
or the locker room. The score is basis points graded A to D, but
critical findings cap the grade: one means no better than C,
three or more mean D, however tidy the paperwork. Closing is
second-person and demands a corrective action when findings or
grade require one. The compliance report is the standing
counterpart: overdue issues, ESD garments past retest, paint
pass rate, open repairs and locker occupancy for one plant as of
an explicit date, each ratio exact basis points.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.factory_common import (
    grade_for_bps,
    insert_child_row,
    ratio_bps,
    require_count,
    require_second_person,
    round_div,
    stamp,
)
from linenloop.factory_esd import esd_due
from linenloop.factory_issues import overdue_issues
from linenloop.factory_plants import get_plant, require_active_plant
from linenloop.records import audit_row, create_coded, fetch_coded_row, list_select

AUDIT_KINDS = ("paint", "esd", "workwear", "locker")
AUDIT_STATUSES = ("planned", "conducted", "closed")

_SELECT = (
    "SELECT x.*, p.code AS plant_code FROM factory_audits x"
    " JOIN factory_plants p ON p.id = x.plant_id"
)
_GRADE_RANK = {"A": 0, "B": 1, "C": 2, "D": 3}


def capped_grade(score_bps: int, critical_count: int) -> str:
    """Grade from score, capped by critical findings."""
    grade = grade_for_bps(score_bps)
    cap = "D" if critical_count >= 3 else "C" if critical_count >= 1 else "A"
    return grade if _GRADE_RANK[grade] >= _GRADE_RANK[cap] else cap


@mutation
def add_audit(
    db: Database,
    actor: str,
    code: str,
    plant_code: str,
    audit_kind: str,
    auditor: str,
    audited_on: str,
) -> Row:
    code = v.require_code(code, "audit code")
    plant = require_active_plant(db, plant_code)
    create_coded(
        db,
        actor,
        "factory_audits",
        "factory_audit",
        "audit",
        {
            "code": code,
            "plant_id": int(plant["id"]),
            "audit_kind": v.require_choice(audit_kind, AUDIT_KINDS, "audit kind"),
            "auditor": v.require_text(auditor, "auditor", 60),
            "audited_on": v.parse_date(audited_on, "audited on").isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_audit(db, code)


def get_audit(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "audit")


def list_audits(
    db: Database, plant_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, AUDIT_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.audited_on, x.code",
        limit,
        ("p.code", plant_code or None),
        ("x.status", cleaned),
    )


@mutation
def add_audit_section(
    db: Database, actor: str, code: str, section: str, earned: int, possible: int
) -> Row:
    record = get_audit(db, code)
    if record["status"] == "closed":
        raise StateError(f"audit {code} is closed; its sections are fixed")
    name = v.require_text(section, "audit section", 60)
    earned_points = require_count(earned, "earned points")
    possible_points = require_count(possible, "possible points", 1)
    if earned_points > possible_points:
        raise ValidationError("earned points cannot exceed possible points")
    existing = db.query_one(
        "SELECT id FROM factory_audit_sections WHERE audit_id = ? AND section = ?",
        (record["id"], name),
    )
    if existing is not None:
        raise ConflictError(f"audit {code} already scores section {name}")
    insert_child_row(
        db,
        "factory_audit_sections",
        {
            "audit_id": int(record["id"]),
            "section": name,
            "earned_points": earned_points,
            "possible_points": possible_points,
        },
    )
    totals = db.query_one(
        "SELECT SUM(earned_points) AS earned, SUM(possible_points) AS possible"
        " FROM factory_audit_sections WHERE audit_id = ?",
        (record["id"],),
    )
    score = round_div(10000 * int(totals["earned"]), int(totals["possible"])) if totals else 0
    db.execute(
        "UPDATE factory_audits SET score_bps = ?, grade = ?, status = 'conducted' WHERE id = ?",
        (score, grade_for_bps(score), record["id"]),
    )
    audit_row(
        db,
        actor,
        "factory_audit.section_add",
        "factory_audit",
        int(record["id"]),
        {"code": code, "section": name, "score_bps": score},
    )
    return get_audit(db, code)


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
    record = get_audit(db, code)
    if record["status"] != "conducted":
        raise StateError(f"audit {code} is {record['status']}; only a conducted audit closes")
    require_second_person(actor, str(record["created_by"]), f"audit {code} closure")
    day = v.parse_date(on, "closed on")
    if day < v.parse_date(str(record["audited_on"]), "audited on"):
        raise ValidationError("an audit cannot close before it was conducted")
    critical = require_count(critical_count, "critical findings")
    grade = capped_grade(int(record["score_bps"]), critical)
    action = corrective_action.strip()
    if (critical or grade in ("C", "D")) and not action:
        raise ValidationError(
            f"audit {code} grade {grade} with {critical} critical finding(s)"
            " needs a corrective action"
        )
    db.execute(
        "UPDATE factory_audits SET status = 'closed', grade = ?, critical_count = ?,"
        " major_count = ?, minor_count = ?, corrective_action = ?, closed_by = ?,"
        " closed_on = ? WHERE id = ?",
        (
            grade,
            critical,
            require_count(major_count, "major findings"),
            require_count(minor_count, "minor findings"),
            action,
            actor,
            day.isoformat(),
            record["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "factory_audit.close",
        "factory_audit",
        int(record["id"]),
        {"code": code, "grade": grade, "score_bps": int(record["score_bps"])},
    )
    return get_audit(db, code)


def _count(db: Database, sql: str, params: tuple[object, ...]) -> int:
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def compliance_report(db: Database, plant_code: str, as_of: str) -> Row:
    """Standing compliance for one plant as of an explicit date."""
    plant = get_plant(db, plant_code)
    day = v.parse_date(as_of, "as of date")
    plant_id = int(plant["id"])
    overdue = overdue_issues(db, day.isoformat(), plant_code)
    esd_overdue = [
        row
        for row in esd_due(db, day.isoformat(), within_days=0, plant_code=plant_code)
        if row["overdue"]
    ]
    paint = db.query_one(
        "SELECT COUNT(*) AS batches,"
        " COALESCE(SUM(CASE WHEN verdict = 'pass' THEN 1 ELSE 0 END), 0) AS passed"
        " FROM factory_paint_batches WHERE plant_id = ? AND washed_on <= ?",
        (plant_id, day.isoformat()),
    )
    lockers = _count(
        db,
        "SELECT COUNT(*) AS n FROM factory_lockers WHERE plant_id = ? AND status <> 'retired'",
        (plant_id,),
    )
    assigned = _count(
        db,
        "SELECT COUNT(*) AS n FROM factory_lockers WHERE plant_id = ? AND status = 'assigned'",
        (plant_id,),
    )
    batches = int(paint["batches"]) if paint else 0
    return {
        "plant_code": plant_code,
        "as_of": day.isoformat(),
        "active_workers": _count(
            db,
            "SELECT COUNT(*) AS n FROM factory_workers WHERE plant_id = ? AND status = 'active'",
            (plant_id,),
        ),
        "issued_garments": _count(
            db,
            "SELECT COUNT(*) AS n FROM factory_issues i"
            " JOIN factory_workers w ON w.id = i.worker_id"
            " WHERE w.plant_id = ? AND i.status = 'issued'",
            (plant_id,),
        ),
        "overdue_issues": len(overdue),
        "esd_overdue": len(esd_overdue),
        "paint_batches": batches,
        "paint_pass_bps": ratio_bps(int(paint["passed"]) if paint else 0, batches),
        "open_repairs": _count(
            db,
            "SELECT COUNT(*) AS n FROM factory_repairs r"
            " JOIN factory_garments g ON g.id = r.garment_id"
            " JOIN factory_programmes p ON p.id = g.programme_id"
            " WHERE p.plant_id = ? AND r.status IN ('open', 'approved')",
            (plant_id,),
        ),
        "lockers": lockers,
        "locker_occupancy_bps": ratio_bps(assigned, lockers),
        "compliant": not overdue and not esd_overdue,
    }
