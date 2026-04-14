"""Cohorts and apprentice enrolment.

A cohort is one intake of a programme, with capacity and dates;
a mentor is a qualified worker with a mentee cap; an apprentice
joins a cohort and is assigned a mentor whose trade matches the
programme and whose load -- and the programme's mentor ratio --
still has room. Enrolment derives the expected end date from the
programme duration so slippage is visible from day one. Hours are
logged as off-the-job and on-the-job minutes; their ratio is the
funding-rule quantity assessed in :mod:`people2_assessments`.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.people2_common import (
    require_active_row,
    require_count,
    stamp,
    worker_code,
)
from linenloop.people2_mentors import get_mentor, mentor_load
from linenloop.people2_programmes import get_programme
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

COHORT_STATUSES = ("planned", "recruiting", "running", "completed", "cancelled")
COHORT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("recruiting", "cancelled"),
    "recruiting": ("running", "cancelled"),
    "running": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
APPRENTICE_STATUSES = ("enrolled", "on_break", "completed", "withdrawn")
APPRENTICE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "enrolled": ("on_break", "completed", "withdrawn"),
    "on_break": ("enrolled", "withdrawn"),
    "completed": (),
    "withdrawn": (),
}

_COHORT_SELECT = (
    "SELECT x.*, p.code AS programme_code FROM people2_cohorts x"
    " JOIN people2_programmes p ON p.id = x.programme_id"
)
_APPRENTICE_SELECT = (
    "SELECT x.*, c.code AS cohort_code, p.code AS programme_code,"
    " m.code AS mentor_code FROM people2_apprentices x"
    " JOIN people2_cohorts c ON c.id = x.cohort_id"
    " JOIN people2_programmes p ON p.id = c.programme_id"
    " LEFT JOIN people2_mentors m ON m.id = x.mentor_id"
)


@mutation
def add_cohort(
    db: Database,
    actor: str,
    code: str,
    programme_code: str,
    name: str,
    starts_on: str,
    ends_on: str,
    capacity: int,
) -> Row:
    programme = get_programme(db, programme_code)
    require_active_row(programme, "apprenticeship programme", programme_code)
    start = v.parse_date(starts_on, "starts on")
    end = v.parse_date(ends_on, "ends on")
    if end < start:
        raise ConflictError(f"cohort ends {end} before it starts {start}")
    create_coded(
        db,
        actor,
        "people2_cohorts",
        "people2_cohort",
        "cohort",
        {
            "code": v.require_code(code, "cohort code"),
            "programme_id": int(programme["id"]),
            "name": v.require_text(name, "cohort name"),
            "starts_on": start.isoformat(),
            "ends_on": end.isoformat(),
            "capacity": require_count(capacity, "capacity", 1, 10000),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_cohort(db, code)


def get_cohort(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _COHORT_SELECT, code, "cohort")


def list_cohorts(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, COHORT_STATUSES)
    return list_select(db, _COHORT_SELECT, "x.starts_on, x.code", limit, ("x.status", cleaned))


@mutation
def set_cohort_status(db: Database, actor: str, code: str, status: str) -> Row:
    cohort = get_cohort(db, code)
    if status.strip().lower() == "completed":
        row = db.query_one(
            "SELECT COUNT(*) AS n FROM people2_apprentices"
            " WHERE cohort_id = ? AND status IN ('enrolled', 'on_break')",
            (cohort["id"],),
        )
        if row and int(row["n"]) > 0:
            raise ConflictError(f"cohort {code} still has {row['n']} apprentice(s) in training")
    move_status(
        db,
        actor,
        "people2_cohorts",
        "people2_cohort",
        "cohort",
        cohort,
        status,
        COHORT_TRANSITIONS,
    )
    return get_cohort(db, code)


@mutation
def enrol_apprentice(
    db: Database,
    actor: str,
    code: str,
    cohort_code: str,
    worker: str,
    started_on: str,
    mentor_code: str = "",
) -> Row:
    cohort = get_cohort(db, cohort_code)
    if cohort["status"] not in ("recruiting", "running"):
        raise ConflictError(
            f"cohort {cohort_code} is {cohort['status']}; enrolment needs recruiting or running"
        )
    programme = get_programme(db, str(cohort["programme_code"]))
    start = v.parse_date(started_on, "started on")
    if not str(cohort["starts_on"]) <= start.isoformat() <= str(cohort["ends_on"]):
        raise ConflictError(
            f"apprentice starts {start} outside cohort {cohort_code}"
            f" ({cohort['starts_on']} to {cohort['ends_on']})"
        )
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM people2_apprentices"
        " WHERE cohort_id = ? AND status IN ('enrolled', 'on_break')",
        (cohort["id"],),
    )
    if row and int(row["n"]) >= int(cohort["capacity"]):
        raise ConflictError(f"cohort {cohort_code} is at capacity {cohort['capacity']}")
    expected_end = start + timedelta(weeks=int(programme["duration_weeks"]))
    create_coded(
        db,
        actor,
        "people2_apprentices",
        "people2_apprentice",
        "apprentice",
        {
            "code": v.require_code(code, "apprentice code"),
            "cohort_id": int(cohort["id"]),
            "worker_code": worker_code(worker),
            "mentor_id": None,
            "started_on": start.isoformat(),
            "expected_end_on": expected_end.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    if mentor_code:
        assign_mentor(db, actor, code, mentor_code)
    return get_apprentice(db, code)


def get_apprentice(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _APPRENTICE_SELECT, code, "apprentice")


def list_apprentices(
    db: Database,
    cohort_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, APPRENTICE_STATUSES)
    return list_select(
        db,
        _APPRENTICE_SELECT,
        "x.code",
        limit,
        ("c.code", cohort_code or None),
        ("x.status", cleaned),
    )


@mutation
def assign_mentor(db: Database, actor: str, apprentice_code: str, mentor_code: str) -> Row:
    apprentice = get_apprentice(db, apprentice_code)
    if apprentice["status"] not in ("enrolled", "on_break"):
        raise ConflictError(
            f"apprentice {apprentice_code} is {apprentice['status']};"
            " only apprentices in training take a mentor"
        )
    mentor = get_mentor(db, mentor_code)
    require_active_row(mentor, "mentor", mentor_code)
    programme = get_programme(db, str(apprentice["programme_code"]))
    if mentor["trade"] != programme["trade"]:
        raise ConflictError(
            f"mentor {mentor_code} trade {mentor['trade']} does not match"
            f" programme trade {programme['trade']}"
        )
    if mentor["worker_code"] == apprentice["worker_code"]:
        raise ConflictError("an apprentice cannot mentor themselves")
    cap = min(int(mentor["max_mentees"]), int(programme["mentor_ratio_max"]))
    load = mentor_load(db, int(mentor["id"]))
    if apprentice["mentor_id"] == mentor["id"]:
        load -= 1
    if load >= cap:
        raise ConflictError(f"mentor {mentor_code} already carries {load} mentee(s); cap is {cap}")
    db.execute(
        "UPDATE people2_apprentices SET mentor_id = ? WHERE id = ?",
        (mentor["id"], apprentice["id"]),
    )
    audit_row(
        db,
        actor,
        "people2_apprentice.mentor",
        "people2_apprentice",
        int(apprentice["id"]),
        {"code": apprentice_code, "mentor": mentor_code},
    )
    return get_apprentice(db, apprentice_code)


@mutation
def log_hours(
    db: Database, actor: str, code: str, off_job_minutes: int, on_job_minutes: int
) -> Row:
    apprentice = get_apprentice(db, code)
    if apprentice["status"] not in ("enrolled", "on_break"):
        raise ConflictError(f"apprentice {code} is {apprentice['status']}; hours are closed")
    off = require_count(off_job_minutes, "off-job minutes", 0, 100000)
    on = require_count(on_job_minutes, "on-job minutes", 0, 100000)
    if off + on == 0:
        raise ConflictError("log at least one minute of training")
    db.execute(
        "UPDATE people2_apprentices SET off_job_minutes = off_job_minutes + ?,"
        " on_job_minutes = on_job_minutes + ? WHERE id = ?",
        (off, on, apprentice["id"]),
    )
    audit_row(
        db,
        actor,
        "people2_apprentice.hours",
        "people2_apprentice",
        int(apprentice["id"]),
        {"code": code, "off_job": off, "on_job": on},
    )
    return get_apprentice(db, code)
