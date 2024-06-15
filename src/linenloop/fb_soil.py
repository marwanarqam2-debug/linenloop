"""Grease and soil grading, and the wash programme it drives.

Kitchen and table linen comes back with a soil load the standard
programme may not shift. An assessment grades a counted batch from
one programme line; the grade maps to a wash programme, extra
chemistry and a surcharge through one stated table, so the plant
and the invoice agree. Applying an assessment writes the wash
override onto the programme line -- the next delivery is washed
the way the soil demanded, not the way the catalogue defaulted.
Grades are operator observations, so the batch size and date are
explicit and a grade inconsistent with its soil score is refused.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.fb_programmes import programme_lines
from linenloop.foodbev_common import (
    bps_amount,
    fetch_programme,
    ratio_bps,
    require_count,
)
from linenloop.items import WASH_PROGRAMS
from linenloop.records import ensure_new_code, fetch_by_code, list_by_status

# grade -> (wash programme, extra chemical ml/piece, surcharge bps of
# rental, soil-score band). The band check keeps a "light" grade on a
# grease-caked batch from under-washing it.
GRADES: dict[str, tuple[str, int, int, int, int]] = {
    "light": ("standard", 0, 0, 0, 24),
    "medium": ("whites_hot", 5, 500, 25, 49),
    "heavy": ("whites_hot", 12, 1200, 50, 74),
    "grease_caked": ("thermal_disinfect", 25, 2500, 75, 100),
}
ASSESSMENT_STATUSES = ("recorded", "applied", "rejected")
_SELECT = (
    "SELECT a.*, p.code AS programme_code, i.code AS item_code,"
    " s.code AS site_code FROM soil_assessments a"
    " JOIN fb_programmes p ON p.id = a.programme_id"
    " JOIN items i ON i.id = a.item_id"
    " JOIN customer_sites s ON s.id = p.site_id"
)


def grade_for_score(soil_score: int) -> str:
    score = require_count(soil_score, "soil score", 0, 100)
    for grade, (_, _, _, low, high) in GRADES.items():
        if low <= score <= high:
            return grade
    raise ValidationError(f"soil score {score} has no grade")  # unreachable; bands tile 0-100


@mutation
def assess_soil(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    item_code: str,
    assessed_on: str,
    pieces: int,
    soil_score: int,
    grade: str,
) -> Row:
    """Grade one counted batch from a programme line."""
    code = v.require_code(code)
    day = v.parse_date(assessed_on, "assessed date")
    count = require_count(pieces, "pieces", 1, 1000000)
    score = require_count(soil_score, "soil score", 0, 100)
    grade = v.require_choice(grade, tuple(GRADES), "soil grade")
    expected = grade_for_score(score)
    if grade != expected:
        raise ValidationError(
            f"soil score {score} is grade {expected}, not {grade};"
            " grade the batch that came back, not the one hoped for"
        )
    programme = fetch_programme(db, programme_code)
    if programme["status"] not in ("active", "paused"):
        raise StateError(f"programme {programme_code} is {programme['status']}")
    line = next(
        (ln for ln in programme_lines(db, int(programme["id"])) if ln["item_code"] == item_code),
        None,
    )
    if line is None:
        raise ConflictError(f"programme {programme_code} has no line for {item_code} to grade")
    wash, chemical_ml, surcharge_bps, _, _ = GRADES[grade]
    if wash not in WASH_PROGRAMS:  # grade table must stay washable
        raise StateError(f"grade {grade} maps to unknown wash programme {wash}")
    surcharge_per_piece = bps_amount(int(line["rental_cents"]), surcharge_bps)
    ensure_new_code(db, "soil_assessments", code, "soil assessment")
    cursor = db.execute(
        "INSERT INTO soil_assessments (code, programme_id, item_id, assessed_on, pieces,"
        " soil_score, grade, wash_program, chemical_ml_per_piece, surcharge_bps,"
        " surcharge_cents, actor, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            programme["id"],
            line["item_id"],
            day.isoformat(),
            count,
            score,
            grade,
            wash,
            chemical_ml,
            surcharge_bps,
            surcharge_per_piece * count,
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "soil_assessment.record",
        "soil_assessment",
        int(cursor.lastrowid or 0),
        {"code": code, "grade": grade, "pieces": count},
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "soil assessment")
    row["chemical_ml_total"] = int(row["chemical_ml_per_piece"]) * int(row["pieces"])
    return row


def list_assessments(
    db: Database, status: str | None = None, programme_code: str | None = None, limit: int = 500
) -> list[Row]:
    rows = list_by_status(db, _SELECT, "a", ASSESSMENT_STATUSES, status, limit)
    if programme_code is not None:
        rows = [row for row in rows if row["programme_code"] == programme_code]
    for row in rows:
        row["chemical_ml_total"] = int(row["chemical_ml_per_piece"]) * int(row["pieces"])
    return rows


@mutation
def apply_assessment(db: Database, actor: str, code: str) -> Row:
    """Apply the grade: the programme line washes this way from now.

    Only the newest recorded assessment for a line may apply --
    applying a stale grade over a fresher one rewinds the wash
    programme to soil that is no longer coming back.
    """
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "soil assessment")
    if row["status"] != "recorded":
        raise StateError(f"soil assessment {code} is {row['status']}")
    newer = db.query_one(
        "SELECT code FROM soil_assessments WHERE programme_id = ? AND item_id = ?"
        " AND status = 'recorded' AND (assessed_on > ? OR (assessed_on = ? AND id > ?))",
        (row["programme_id"], row["item_id"], row["assessed_on"], row["assessed_on"], row["id"]),
    )
    if newer:
        raise ConflictError(
            f"soil assessment {newer['code']} is newer for this line; apply or reject it first"
        )
    db.execute(
        "UPDATE fb_programme_lines SET wash_program_override = ?"
        " WHERE programme_id = ? AND item_id = ?",
        (row["wash_program"], row["programme_id"], row["item_id"]),
    )
    db.execute("UPDATE soil_assessments SET status = 'applied' WHERE id = ?", (row["id"],))
    db.audit(
        actor,
        "soil_assessment.apply",
        "soil_assessment",
        int(row["id"]),
        {"code": code, "wash_program": row["wash_program"]},
    )
    return get_assessment(db, code)


@mutation
def reject_assessment(db: Database, actor: str, code: str, reason: str) -> Row:
    row = fetch_by_code(db, _SELECT + " WHERE a.code = ?", code, "soil assessment")
    if row["status"] != "recorded":
        raise StateError(f"soil assessment {code} is {row['status']}")
    db.execute("UPDATE soil_assessments SET status = 'rejected' WHERE id = ?", (row["id"],))
    db.audit(
        actor,
        "soil_assessment.reject",
        "soil_assessment",
        int(row["id"]),
        {"code": code, "reason": v.require_text(reason, "reason")},
    )
    return get_assessment(db, code)


def soil_summary(db: Database, programme_code: str, period_start: str, period_end: str) -> Row:
    """Grade mix and surcharge over a period; heavy share in bps."""
    start, end = v.parse_period(period_start, period_end)
    programme = fetch_programme(db, programme_code)
    rows = db.query(
        "SELECT grade, SUM(pieces) AS pieces, SUM(surcharge_cents) AS surcharge_cents,"
        " COUNT(*) AS assessments FROM soil_assessments"
        " WHERE programme_id = ? AND assessed_on BETWEEN ? AND ? AND status <> 'rejected'"
        " GROUP BY grade ORDER BY grade",
        (programme["id"], start.isoformat(), end.isoformat()),
    )
    total_pieces = sum(int(r["pieces"]) for r in rows)
    heavy = sum(int(r["pieces"]) for r in rows if r["grade"] in ("heavy", "grease_caked"))
    return {
        "programme_code": programme_code,
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "grades": rows,
        "total_pieces": total_pieces,
        "heavy_bps": ratio_bps(heavy, total_pieces) if total_pieces else None,
        "surcharge_cents": sum(int(r["surcharge_cents"]) for r in rows),
    }
