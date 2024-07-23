"""Access log for resident/student records.

Every access can be logged with a stated reason; handovers log
themselves. Attribution, not authentication: the log records who the
operator said accessed what and why, in the audit trail.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.careedu_common import fetch_institution, fetch_person, insert_row, row_by_id
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ConflictError
from linenloop.records import list_select

ACCESS_ACTIONS = ("view", "collect", "handover", "export", "claim")


def log_access(
    db: Database,
    actor: str,
    institution_id: int,
    person_id: int | None,
    action: str,
    reason: str,
    on: date,
) -> int:
    return insert_row(
        db,
        actor,
        "careedu_access_log",
        "careedu_access",
        "careedu_access.record",
        {
            "institution_id": institution_id,
            "person_id": person_id,
            "action": action,
            "reason": reason,
            "occurred_on": on.isoformat(),
            "actor": actor,
            "created_at": utc_now(),
        },
        {"action": action},
    )


@mutation
def record_access(
    db: Database,
    actor: str,
    institution_code: str,
    person_code: str,
    action: str,
    reason: str,
    occurred_on: str,
) -> Row:
    """Log access to a person's records, with a stated reason, always."""
    institution = fetch_institution(db, institution_code)
    person_id: int | None = None
    if person_code:
        person = fetch_person(db, person_code)
        if int(person["institution_id"]) != int(institution["id"]):
            raise ConflictError(f"person {person_code} is not at institution {institution_code}")
        person_id = int(person["id"])
    row_id = log_access(
        db,
        actor,
        int(institution["id"]),
        person_id,
        v.require_choice(action, ACCESS_ACTIONS, "access action"),
        v.require_text(reason, "access reason"),
        v.parse_date(occurred_on, "occurred date"),
    )
    return row_by_id(db, "careedu_access_log", row_id)


def list_access_log(
    db: Database, institution_code: str, person_code: str | None = None, limit: int = 500
) -> list[Row]:
    institution = fetch_institution(db, institution_code)
    person_id = int(fetch_person(db, person_code)["id"]) if person_code else None
    select = (
        "SELECT a.*, i.code AS institution_code, p.code AS person_code"
        " FROM careedu_access_log a JOIN careedu_institutions i ON i.id = a.institution_id"
        " LEFT JOIN careedu_people p ON p.id = a.person_id"
    )
    return list_select(
        db,
        select,
        "a.id",
        limit,
        ("a.institution_id", int(institution["id"])),
        ("a.person_id", person_id),
    )
