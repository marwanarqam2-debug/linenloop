"""Wellbeing surveys with exact dimension scoring.

A survey is a set of weighted questions on a fixed scale, grouped
into dimensions (energy, sleep, workload, support), some
reverse-scored so agreement is not always the healthy answer.
Each answer normalises exactly -- ``(value - 1) / (scale - 1)``,
or mirrored for reverse items -- and a respondent's total is the
weighted mean in basis points, rounded once from the exact
fraction. Closing a survey (a second-person act, so the person
who ran it does not grade it) freezes the respondent count, the
mean, and one summary row per dimension; answers beneath them
travel in the export so every score can be recomputed. One
response per worker: a second submission is refused, not merged.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    insert_child_row,
    require_count,
    stamp,
)
from linenloop.people2_wellbeing import get_wellbeing_programme
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

SURVEY_STATUSES = ("draft", "open", "closed")
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open",),
    "open": ("closed",),
    "closed": (),
}

_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM people2_surveys x"
    " LEFT JOIN people2_wellbeing_programmes p ON p.id = x.programme_id"
)


@mutation
def add_survey(
    db: Database,
    actor: str,
    code: str,
    name: str,
    opens_on: str,
    closes_on: str,
    programme_code: str = "",
    scale_max: int = 5,
) -> Row:
    opens = v.parse_date(opens_on, "opens on")
    closes = v.parse_date(closes_on, "closes on")
    if closes < opens:
        raise ConflictError(f"survey closes {closes} before it opens {opens}")
    programme_id: int | None = None
    if programme_code:
        programme_id = int(get_wellbeing_programme(db, programme_code)["id"])
    create_coded(
        db,
        actor,
        "people2_surveys",
        "people2_survey",
        "survey",
        {
            "code": v.require_code(code, "survey code"),
            "programme_id": programme_id,
            "name": v.require_text(name, "survey name"),
            "scale_max": require_count(scale_max, "scale max", 2, 10),
            "opens_on": opens.isoformat(),
            "closes_on": closes.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_survey(db, code)


def get_survey(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "survey")


def list_surveys(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, SURVEY_STATUSES)
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def add_question(
    db: Database,
    actor: str,
    survey_code: str,
    sequence: int,
    dimension: str,
    prompt: str,
    reverse_scored: bool = False,
    weight: int = 1,
) -> Row:
    survey = get_survey(db, survey_code)
    if survey["status"] != "draft":
        raise ConflictError(
            f"survey {survey_code} is {survey['status']}; questions are fixed once it opens"
        )
    if type(reverse_scored) is not bool:
        raise ValidationError("reverse_scored must be true or false")
    seq = require_count(sequence, "sequence", 1, 200)
    existing = db.query_one(
        "SELECT id FROM people2_survey_questions WHERE survey_id = ? AND sequence = ?",
        (survey["id"], seq),
    )
    if existing:
        raise ConflictError(f"survey {survey_code} already has question {seq}")
    row_id = insert_child_row(
        db,
        "people2_survey_questions",
        {
            "survey_id": int(survey["id"]),
            "sequence": seq,
            "dimension": v.require_code(dimension, "dimension"),
            "prompt": v.require_text(prompt, "prompt", 500),
            "reverse_scored": 1 if reverse_scored else 0,
            "weight": require_count(weight, "weight", 1, 100),
        },
    )
    audit_row(
        db,
        actor,
        "people2_survey.question",
        "people2_survey",
        int(survey["id"]),
        {"code": survey_code, "sequence": seq},
    )
    return {
        "id": row_id,
        "survey_code": survey_code,
        "sequence": seq,
        "dimension": dimension,
        "reverse_scored": 1 if reverse_scored else 0,
    }


def survey_questions(db: Database, survey_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM people2_survey_questions WHERE survey_id = ? ORDER BY sequence",
        (survey_id,),
    )


@mutation
def set_survey_status(db: Database, actor: str, code: str, status: str) -> Row:
    survey = get_survey(db, code)
    if status.strip().lower() == "open" and not survey_questions(db, int(survey["id"])):
        raise ConflictError(f"survey {code} has no questions to open with")
    if status.strip().lower() == "closed":
        raise ConflictError("close a survey with close_survey so scores are frozen")
    move_status(
        db,
        actor,
        "people2_surveys",
        "people2_survey",
        "survey",
        survey,
        status,
        TRANSITIONS,
    )
    return get_survey(db, code)
