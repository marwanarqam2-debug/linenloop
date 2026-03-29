"""Apprenticeship programmes and their weighted milestones.

A programme is the standard an apprentice is developed against:
trade and level, duration, the off-the-job training share the
funding rules demand, how many apprentices one mentor may carry,
and the pass mark every milestone assessment is judged by.
Milestones are the weighted steps of that standard; their weights
must sum to exactly 10000 basis points before the programme may
activate, so progress is always a share of a whole standard and
never of whatever happened to be defined. Milestones may only be
added while the programme is draft -- a live standard does not
move under the cohort being assessed against it.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    require_bps,
    require_count,
    stamp,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

PROGRAMME_STATUSES = ("draft", "active", "closed")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "closed"),
    "active": ("closed",),
    "closed": (),
}
MILESTONE_KINDS = ("practical", "knowledge", "behaviour", "gateway", "endpoint")

_SELECT = "SELECT x.* FROM people2_programmes x"
_MILESTONE_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM people2_milestones x"
    " JOIN people2_programmes p ON p.id = x.programme_id"
)


@mutation
def add_programme(
    db: Database,
    actor: str,
    code: str,
    name: str,
    trade: str,
    duration_weeks: int,
    level: int = 2,
    off_job_target_bps: int = 2000,
    mentor_ratio_max: int = 4,
    pass_mark_bps: int = 5000,
) -> Row:
    create_coded(
        db,
        actor,
        "people2_programmes",
        "people2_programme",
        "apprenticeship programme",
        {
            "code": v.require_code(code, "programme code"),
            "name": v.require_text(name, "programme name"),
            "trade": v.require_code(trade, "trade"),
            "level": require_count(level, "level", 1, 7),
            "duration_weeks": require_count(duration_weeks, "duration weeks", 1, 520),
            "off_job_target_bps": require_bps(off_job_target_bps, "off-job target bps"),
            "mentor_ratio_max": require_count(mentor_ratio_max, "mentor ratio max", 1, 50),
            "pass_mark_bps": require_bps(pass_mark_bps, "pass mark bps"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_programme(db, code)


def get_programme(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "apprenticeship programme")


def list_programmes(
    db: Database, status: str | None = None, trade: str | None = None, limit: int = 500
) -> list[Row]:
    cleaned = v.check_listing(limit, status, PROGRAMME_STATUSES)
    return list_select(
        db,
        _SELECT,
        "x.code",
        limit,
        ("x.status", cleaned),
        ("x.trade", trade or None),
    )


def milestone_weight_total(db: Database, programme_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(weight_bps), 0) AS total FROM people2_milestones"
        " WHERE programme_id = ? AND status = 'active'",
        (programme_id,),
    )
    return int(row["total"]) if row else 0


@mutation
def set_programme_status(db: Database, actor: str, code: str, status: str) -> Row:
    programme = get_programme(db, code)
    if status.strip().lower() == "active":
        total = milestone_weight_total(db, int(programme["id"]))
        if total != 10000:
            raise ConflictError(
                f"programme {code} milestone weights sum to {total} bps;"
                " exactly 10000 is required to activate"
            )
    if status.strip().lower() == "closed" and programme["status"] == "active":
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM people2_apprentices a"
            " JOIN people2_cohorts c ON c.id = a.cohort_id"
            " WHERE c.programme_id = ? AND a.status IN ('enrolled', 'on_break')",
            (programme["id"],),
        )
        if row and int(row["n"]) > 0:
            raise ConflictError(f"programme {code} still has {row['n']} apprentice(s) in training")
    move_status(
        db,
        actor,
        "people2_programmes",
        "people2_programme",
        "apprenticeship programme",
        programme,
        status,
        TRANSITIONS,
    )
    return get_programme(db, code)


@mutation
def add_milestone(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    name: str,
    sequence: int,
    due_week: int,
    weight_bps: int,
    kind: str = "practical",
) -> Row:
    programme = get_programme(db, programme_code)
    if programme["status"] != "draft":
        raise ConflictError(
            f"programme {programme_code} is {programme['status']};"
            " milestones are fixed once it leaves draft"
        )
    seq = require_count(sequence, "sequence", 1, 200)
    due = require_count(due_week, "due week", 1, int(programme["duration_weeks"]))
    weight = require_bps(weight_bps, "weight bps")
    if weight == 0:
        raise ValidationError("milestone weight bps must be positive")
    total = milestone_weight_total(db, int(programme["id"]))
    if total + weight > 10000:
        raise ConflictError(f"milestone weights would sum to {total + weight} bps, over 10000")
    duplicate = db.query_one(
        "SELECT id FROM people2_milestones WHERE programme_id = ? AND sequence = ?",
        (programme["id"], seq),
    )
    if duplicate:
        raise ConflictError(f"programme {programme_code} already has a milestone at sequence {seq}")
    create_coded(
        db,
        actor,
        "people2_milestones",
        "people2_milestone",
        "milestone",
        {
            "code": v.require_code(code, "milestone code"),
            "programme_id": int(programme["id"]),
            "name": v.require_text(name, "milestone name"),
            "sequence": seq,
            "due_week": due,
            "weight_bps": weight,
            "kind": v.require_choice(kind, MILESTONE_KINDS, "milestone kind"),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_milestone(db, code)


def get_milestone(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _MILESTONE_SELECT, code, "milestone")


def list_milestones(db: Database, programme_code: str, limit: int = 500) -> list[Row]:
    programme = get_programme(db, programme_code)
    v.require_int(limit, "limit", 1, 10000)
    return db.query(
        f"{_MILESTONE_SELECT} WHERE x.programme_id = ? ORDER BY x.sequence LIMIT ?",
        (programme["id"], limit),
    )
