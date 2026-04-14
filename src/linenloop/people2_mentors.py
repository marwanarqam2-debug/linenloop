"""Mentors: qualified workers with a mentee cap.

A mentor carries apprentices up to the smaller of their own cap
and the programme's mentor ratio (checked at assignment in
:mod:`people2_cohorts`); load counts apprentices still in
training, so a completion frees a place immediately.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.people2_common import (
    require_count,
    stamp,
    worker_code,
)
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
)

MENTOR_STATUSES = ("active", "suspended", "retired")
MENTOR_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
_SELECT = "SELECT x.* FROM people2_mentors x"


@mutation
def add_mentor(
    db: Database,
    actor: str,
    code: str,
    worker: str,
    name: str,
    trade: str,
    qualified_on: str,
    max_mentees: int = 4,
) -> Row:
    worker = worker_code(worker)
    existing = db.query_one("SELECT code FROM people2_mentors WHERE worker_code = ?", (worker,))
    if existing:
        raise ConflictError(f"worker {worker} is already mentor {existing['code']}")
    create_coded(
        db,
        actor,
        "people2_mentors",
        "people2_mentor",
        "mentor",
        {
            "code": v.require_code(code, "mentor code"),
            "worker_code": worker,
            "name": v.require_text(name, "mentor name"),
            "trade": v.require_code(trade, "trade"),
            "max_mentees": require_count(max_mentees, "max mentees", 1, 50),
            "qualified_on": v.parse_date(qualified_on, "qualified on").isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_mentor(db, code)


def get_mentor(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "mentor")


def list_mentors(db: Database, status: str | None = None, limit: int = 500) -> list[Row]:
    cleaned = v.check_listing(limit, status, MENTOR_STATUSES)
    return list_select(db, _SELECT, "x.code", limit, ("x.status", cleaned))


@mutation
def set_mentor_status(db: Database, actor: str, code: str, status: str) -> Row:
    mentor = get_mentor(db, code)
    move_status(
        db,
        actor,
        "people2_mentors",
        "people2_mentor",
        "mentor",
        mentor,
        status,
        MENTOR_TRANSITIONS,
    )
    return get_mentor(db, code)


def mentor_load(db: Database, mentor_id: int) -> int:
    row = db.query_one(
        "SELECT COUNT(*) AS n FROM people2_apprentices"
        " WHERE mentor_id = ? AND status IN ('enrolled', 'on_break')",
        (mentor_id,),
    )
    return int(row["n"]) if row else 0
