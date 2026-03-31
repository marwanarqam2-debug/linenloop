"""Wellbeing survey responses and exact dimension scoring.

Split from people2_surveys: that module defines the survey and
its questions; this one records one response per worker with
exactly normalised weighted totals, closes a survey as a
second-person act freezing respondent count, mean and per-
dimension summaries, and shapes the detail view. Answers travel
in the export so every score can be recomputed."""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, ValidationError
from linenloop.people2_common import (
    insert_child_row,
    require_count,
    round_fraction,
    worker_code,
)
from linenloop.people2_surveys import TRANSITIONS, get_survey, survey_questions
from linenloop.records import audit_row, move_status, require_second_person


def _normalised(value: int, scale_max: int, reverse: bool) -> Fraction:
    if reverse:
        return Fraction(scale_max - value, scale_max - 1)
    return Fraction(value - 1, scale_max - 1)


@mutation
def add_response(
    db: Database,
    actor: str,
    survey_code: str,
    worker: str,
    submitted_on: str,
    answers: list[int],
) -> Row:
    survey = get_survey(db, survey_code)
    if survey["status"] != "open":
        raise ConflictError(f"survey {survey_code} is {survey['status']}, not open")
    day = v.parse_date(submitted_on, "submitted on")
    if not str(survey["opens_on"]) <= day.isoformat() <= str(survey["closes_on"]):
        raise ConflictError(
            f"response on {day} is outside survey window"
            f" {survey['opens_on']} to {survey['closes_on']}"
        )
    worker = worker_code(worker)
    questions = survey_questions(db, int(survey["id"]))
    if len(answers) != len(questions):
        raise ValidationError(
            f"survey {survey_code} has {len(questions)} questions; {len(answers)} answers given"
        )
    scale = int(survey["scale_max"])
    weighted = Fraction(0)
    total_weight = 0
    for question, value in zip(questions, answers, strict=True):
        checked = require_count(value, "answer", 1, scale)
        weighted += int(question["weight"]) * _normalised(
            checked, scale, bool(question["reverse_scored"])
        )
        total_weight += int(question["weight"])
    existing = db.query_one(
        "SELECT id FROM people2_survey_responses WHERE survey_id = ? AND worker_code = ?",
        (survey["id"], worker),
    )
    if existing:
        raise ConflictError(f"worker {worker} already responded to {survey_code}")
    total_bps = round_fraction(weighted * 10000 / total_weight)
    response_id = insert_child_row(
        db,
        "people2_survey_responses",
        {
            "survey_id": int(survey["id"]),
            "worker_code": worker,
            "submitted_on": day.isoformat(),
            "total_bps": total_bps,
        },
    )
    for question, value in zip(questions, answers, strict=True):
        insert_child_row(
            db,
            "people2_survey_answers",
            {"response_id": response_id, "question_id": int(question["id"]), "value": int(value)},
        )
    audit_row(
        db,
        actor,
        "people2_survey.response",
        "people2_survey",
        int(survey["id"]),
        {"code": survey_code, "worker": worker},
    )
    return {
        "id": response_id,
        "survey_code": survey_code,
        "worker_code": worker,
        "submitted_on": day.isoformat(),
        "total_bps": total_bps,
    }


@mutation
def close_survey(db: Database, actor: str, code: str, on: str) -> Row:
    survey = get_survey(db, code)
    if survey["status"] != "open":
        raise ConflictError(f"survey {code} is {survey['status']}, not open")
    require_second_person(actor, str(survey["created_by"]), "closing a survey")
    day = v.parse_date(on, "closed on")
    responses = db.query(
        "SELECT * FROM people2_survey_responses WHERE survey_id = ?", (survey["id"],)
    )
    if not responses:
        raise ConflictError(f"survey {code} has no responses to close with")
    questions = {int(q["id"]): q for q in survey_questions(db, int(survey["id"]))}
    scale = int(survey["scale_max"])
    answers = db.query(
        "SELECT a.question_id, a.value FROM people2_survey_answers a"
        " JOIN people2_survey_responses r ON r.id = a.response_id"
        " WHERE r.survey_id = ?",
        (survey["id"],),
    )
    # Dimension means weight each answer as the respondent total does.
    totals: dict[str, Fraction] = {}
    weights: dict[str, int] = {}
    counts: dict[str, int] = {}
    for answer in answers:
        question = questions[int(answer["question_id"])]
        dim = str(question["dimension"])
        totals[dim] = totals.get(dim, Fraction(0)) + int(question["weight"]) * _normalised(
            int(answer["value"]), scale, bool(question["reverse_scored"])
        )
        weights[dim] = weights.get(dim, 0) + int(question["weight"])
        counts[dim] = counts.get(dim, 0) + 1
    for dimension in sorted(totals):
        mean_bps = round_fraction(totals[dimension] * 10000 / weights[dimension])
        insert_child_row(
            db,
            "people2_survey_dimensions",
            {
                "survey_id": int(survey["id"]),
                "dimension": dimension,
                "mean_bps": mean_bps,
                "answer_count": counts[dimension],
            },
        )
    mean_bps = round_fraction(Fraction(sum(int(r["total_bps"]) for r in responses), len(responses)))
    move_status(
        db,
        actor,
        "people2_surveys",
        "people2_survey",
        "survey",
        survey,
        "closed",
        TRANSITIONS,
        extra={
            "respondent_count": len(responses),
            "mean_bps": mean_bps,
            "closed_by": actor,
            "closed_on": day.isoformat(),
        },
    )
    return survey_detail(db, code)


def survey_detail(db: Database, code: str) -> Row:
    survey = get_survey(db, code)
    dimensions = db.query(
        "SELECT dimension, mean_bps, answer_count FROM people2_survey_dimensions"
        " WHERE survey_id = ? ORDER BY dimension",
        (survey["id"],),
    )
    return {**survey, "dimensions": dimensions}
