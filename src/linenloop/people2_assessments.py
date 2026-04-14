"""Milestone assessments, apprentice progress and completion.

An assessment scores one apprentice against one milestone of
their programme; the outcome follows the programme pass mark, and
the assessor is never the apprentice's own mentor -- the person
who coached the work does not grade it. Resits are new attempts;
the latest recorded attempt per milestone is the one progress
counts, so a voided or superseded score never inflates it.
Progress is exact: passed milestone weight, the weighted score
over attempted milestones, and the off-the-job ratio, all in
basis points. Completion is guarded by all three: every
milestone passed, the off-the-job target met, and a mentor of
record -- and it stamps the grade band the weighted score earns.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.people2_cohorts import (
    APPRENTICE_TRANSITIONS,
    get_apprentice,
    get_cohort,
)
from linenloop.people2_common import (
    grade_for_bps,
    ratio_bps,
    require_bps,
    round_div,
    round_fraction,
    stamp,
)
from linenloop.people2_programmes import get_milestone, get_programme, list_milestones
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
)

_SELECT = (
    "SELECT x.*, a.code AS apprentice_code, m.code AS milestone_code"
    " FROM people2_assessments x"
    " JOIN people2_apprentices a ON a.id = x.apprentice_id"
    " JOIN people2_milestones m ON m.id = x.milestone_id"
)


@mutation
def add_assessment(
    db: Database,
    actor: str,
    code: str,
    apprentice_code: str,
    milestone_code: str,
    assessed_on: str,
    assessor: str,
    score_bps: int,
) -> Row:
    apprentice = get_apprentice(db, apprentice_code)
    if apprentice["status"] != "enrolled":
        raise ConflictError(
            f"apprentice {apprentice_code} is {apprentice['status']}; assessment needs enrolled"
        )
    milestone = get_milestone(db, milestone_code)
    if milestone["programme_code"] != apprentice["programme_code"]:
        raise ConflictError(
            f"milestone {milestone_code} belongs to {milestone['programme_code']},"
            f" not {apprentice['programme_code']}"
        )
    day = v.parse_date(assessed_on, "assessed on")
    if day.isoformat() < str(apprentice["started_on"]):
        raise ConflictError(f"assessment on {day} predates enrolment {apprentice['started_on']}")
    assessor = v.require_text(assessor, "assessor", 100)
    if apprentice["mentor_id"] is not None:
        mentor = db.query_one(
            "SELECT worker_code FROM people2_mentors WHERE id = ?",
            (apprentice["mentor_id"],),
        )
        if mentor and str(mentor["worker_code"]).lower() == assessor.lower():
            raise ConflictError("the apprentice's mentor cannot assess them")
    if assessor.lower() == str(apprentice["worker_code"]).lower():
        raise ConflictError("an apprentice cannot assess themselves")
    programme = get_programme(db, str(apprentice["programme_code"]))
    score = require_bps(score_bps, "score bps")
    row = db.query_one(
        "SELECT COALESCE(MAX(attempt_no), 0) AS n FROM people2_assessments"
        " WHERE apprentice_id = ? AND milestone_id = ?",
        (apprentice["id"], milestone["id"]),
    )
    attempt = int(row["n"]) + 1 if row else 1
    create_coded(
        db,
        actor,
        "people2_assessments",
        "people2_assessment",
        "assessment",
        {
            "code": v.require_code(code, "assessment code"),
            "apprentice_id": int(apprentice["id"]),
            "milestone_id": int(milestone["id"]),
            "attempt_no": attempt,
            "assessed_on": day.isoformat(),
            "assessor": assessor,
            "score_bps": score,
            "outcome": "pass" if score >= int(programme["pass_mark_bps"]) else "fail",
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_assessment(db, code)


def get_assessment(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "assessment")


def list_assessments(
    db: Database, apprentice_code: str | None = None, limit: int = 500
) -> list[Row]:
    v.require_int(limit, "limit", 1, 10000)
    return list_select(
        db,
        _SELECT,
        "a.code, x.assessed_on, x.code",
        limit,
        ("a.code", apprentice_code or None),
    )


@mutation
def void_assessment(db: Database, actor: str, code: str) -> Row:
    assessment = get_assessment(db, code)
    if assessment["status"] != "recorded":
        raise ConflictError(f"assessment {code} is already {assessment['status']}")
    require_second_person(actor, str(assessment["created_by"]), "voiding an assessment")
    move_status(
        db,
        actor,
        "people2_assessments",
        "people2_assessment",
        "assessment",
        assessment,
        "void",
        {"recorded": ("void",), "void": ()},
        extra={"voided_by": actor},
    )
    return get_assessment(db, code)


def _latest_attempts(db: Database, apprentice_id: int) -> dict[int, Row]:
    rows = db.query(
        "SELECT * FROM people2_assessments WHERE apprentice_id = ?"
        " AND status = 'recorded' ORDER BY milestone_id, attempt_no",
        (apprentice_id,),
    )
    latest: dict[int, Row] = {}
    for row in rows:
        latest[int(row["milestone_id"])] = row
    return latest


def apprentice_progress(db: Database, code: str) -> Row:
    apprentice = get_apprentice(db, code)
    programme = get_programme(db, str(apprentice["programme_code"]))
    milestones = list_milestones(db, str(apprentice["programme_code"]))
    latest = _latest_attempts(db, int(apprentice["id"]))
    passed_weight = 0
    attempted_weight = 0
    weighted = Fraction(0)
    detail: list[Row] = []
    for milestone in milestones:
        attempt = latest.get(int(milestone["id"]))
        weight = int(milestone["weight_bps"])
        if attempt is not None:
            attempted_weight += weight
            weighted += Fraction(weight * int(attempt["score_bps"]), 10000)
            if attempt["outcome"] == "pass":
                passed_weight += weight
        detail.append(
            {
                "milestone_code": milestone["code"],
                "weight_bps": weight,
                "score_bps": int(attempt["score_bps"]) if attempt else None,
                "outcome": attempt["outcome"] if attempt else "not_attempted",
            }
        )
    weighted_score = round_fraction(weighted * 10000 / attempted_weight) if attempted_weight else 0
    off = int(apprentice["off_job_minutes"])
    on = int(apprentice["on_job_minutes"])
    off_ratio = ratio_bps(off, off + on)
    eligible = (
        passed_weight == 10000
        and off_ratio >= int(programme["off_job_target_bps"])
        and apprentice["mentor_id"] is not None
    )
    return {
        **apprentice,
        "passed_weight_bps": passed_weight,
        "attempted_weight_bps": attempted_weight,
        "weighted_score_bps": weighted_score,
        "grade_band": grade_for_bps(weighted_score) if attempted_weight else "",
        "off_job_ratio_bps": off_ratio,
        "off_job_target_bps": int(programme["off_job_target_bps"]),
        "completion_eligible": eligible,
        "milestones": detail,
    }


@mutation
def set_apprentice_status(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    apprentice = get_apprentice(db, code)
    target = status.strip().lower()
    extra: dict[str, object] = {}
    if target == "completed":
        progress = apprentice_progress(db, code)
        if not progress["completion_eligible"]:
            raise ConflictError(
                f"apprentice {code} is not completion-eligible:"
                f" passed {progress['passed_weight_bps']}/10000 bps,"
                f" off-job {progress['off_job_ratio_bps']}"
                f"/{progress['off_job_target_bps']} bps,"
                f" mentor {'set' if apprentice['mentor_id'] else 'missing'}"
            )
        day = v.parse_date(on, "completed on") if on else None
        if day is None:
            raise ConflictError("completing an apprentice needs the completion date")
        if day.isoformat() < str(apprentice["started_on"]):
            raise ConflictError(f"completion {day} predates enrolment")
        extra = {
            "completed_on": day.isoformat(),
            "grade": grade_for_bps(int(progress["weighted_score_bps"])),
        }
    move_status(
        db,
        actor,
        "people2_apprentices",
        "people2_apprentice",
        "apprentice",
        apprentice,
        status,
        APPRENTICE_TRANSITIONS,
        extra=extra,
    )
    return get_apprentice(db, code)


def cohort_report(db: Database, cohort_code: str) -> Row:
    cohort = get_cohort(db, cohort_code)
    apprentices = db.query(
        "SELECT code, status FROM people2_apprentices WHERE cohort_id = ? ORDER BY code",
        (cohort["id"],),
    )
    counts: dict[str, int] = {}
    passed_total = 0
    eligible = 0
    for apprentice in apprentices:
        counts[str(apprentice["status"])] = counts.get(str(apprentice["status"]), 0) + 1
        progress = apprentice_progress(db, str(apprentice["code"]))
        passed_total += int(progress["passed_weight_bps"])
        eligible += 1 if progress["completion_eligible"] else 0
    total = len(apprentices)
    return {
        "cohort_code": cohort_code,
        "programme_code": cohort["programme_code"],
        "status": cohort["status"],
        "capacity": int(cohort["capacity"]),
        "apprentices": total,
        "enrolled": counts.get("enrolled", 0),
        "on_break": counts.get("on_break", 0),
        "completed": counts.get("completed", 0),
        "withdrawn": counts.get("withdrawn", 0),
        "mean_passed_weight_bps": round_div(passed_total, total) if total else 0,
        "completion_eligible": eligible,
        "fill_bps": ratio_bps(
            counts.get("enrolled", 0) + counts.get("on_break", 0), int(cohort["capacity"])
        ),
    }
