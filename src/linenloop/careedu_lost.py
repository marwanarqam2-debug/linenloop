"""Lost property: retention, claim and disposal.

Found property is held until the institution's stated retention
period runs out. Claiming named property needs an authorised
collector for that person; disposing of it needs the retention date
reached, a stated method, and -- where safeguarding applies -- a
second person witnessing. Nothing is disposed of early because a
shelf is full: the retention date is the promise made to families.
"""

from __future__ import annotations

from datetime import timedelta

from linenloop import validation as v
from linenloop.careedu_common import (
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
)
from linenloop.careedu_garments import GARMENT_CATEGORIES
from linenloop.careedu_safeguarding import require_authorised_collector
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, list_select, record_status_change

LOST_STATUSES = ("held", "claimed", "disposed", "donated")
DISPOSAL_METHODS = ("disposed", "donated")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "held": ("claimed", "disposed", "donated"),
    "claimed": (),
    "disposed": (),
    "donated": (),
}
_SELECT = (
    "SELECT l.*, i.code AS institution_code, p.code AS person_code,"
    " c.code AS collector_code FROM careedu_lost_property l"
    " JOIN careedu_institutions i ON i.id = l.institution_id"
    " LEFT JOIN careedu_people p ON p.id = l.person_id"
    " LEFT JOIN careedu_collectors c ON c.id = l.claimed_by_collector_id"
)


@mutation
def add_lost_property(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    person_code: str,
    category: str,
    description: str,
    found_on: str,
) -> Row:
    """Log found property; retention runs from the found date, stated days."""
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    person_id: int | None = None
    if person_code:
        person = fetch_person(db, person_code)
        if int(person["institution_id"]) != int(institution["id"]):
            raise ConflictError(f"person {person_code} is not at institution {institution_code}")
        person_id = int(person["id"])
    found = v.parse_date(found_on, "found date")
    retention_until = found + timedelta(days=int(institution["retention_days"]))
    insert_coded(
        db,
        actor,
        "careedu_lost_property",
        "careedu_lost_property",
        code,
        {
            "institution_id": int(institution["id"]),
            "person_id": person_id,
            "category": v.require_choice(category, GARMENT_CATEGORIES, "category"),
            "description": v.require_text(description, "description"),
            "found_on": found.isoformat(),
            "retention_until": retention_until.isoformat(),
        },
    )
    return get_lost_property(db, code)


def get_lost_property(db: Database, code: str) -> Row:
    return fetch_coded(
        db, "careedu_lost_property", code, "lost property", _SELECT + " WHERE l.code = ?"
    )


def list_lost_property(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    checked = v.check_listing(limit, status, LOST_STATUSES)
    return list_select(
        db,
        _SELECT,
        "l.retention_until, l.code",
        limit,
        ("l.status", checked),
        ("l.institution_id", institution_id),
    )


def _held(db: Database, code: str) -> Row:
    row = get_lost_property(db, code)
    if str(row["status"]) != "held":
        raise StateError(f"lost property {code} is {row['status']}, not held")
    return row


@mutation
def claim_lost_property(db: Database, actor: str, code: str, collector_code: str, on: str) -> Row:
    """Release held property to an authorised collector, in window."""
    row = _held(db, code)
    day = v.parse_date(on, "claim date")
    if day < v.parse_date(str(row["found_on"]), "found date"):
        raise ConflictError("claim date is before the found date")
    person_id = int(row["person_id"]) if row["person_id"] is not None else None
    collector = require_authorised_collector(
        db, collector_code, int(row["institution_id"]), person_id, day
    )
    db.execute(
        "UPDATE careedu_lost_property SET claimed_by_collector_id = ? WHERE id = ?",
        (collector["id"], row["id"]),
    )
    record_status_change(
        db, actor, "careedu_lost_property", "careedu_lost_property", code, row, "claimed"
    )
    return get_lost_property(db, code)


@mutation
def dispose_lost_property(
    db: Database, actor: str, code: str, method: str, witness_ref: str, on: str
) -> Row:
    """Dispose or donate after retention, witnessed where safeguarding applies."""
    row = _held(db, code)
    target = v.require_choice(method, DISPOSAL_METHODS, "disposal method")
    check_transition(str(row["status"]), target, _TRANSITIONS, "lost property", code)
    day = v.parse_date(on, "disposal date")
    if day < v.parse_date(str(row["retention_until"]), "retention date"):
        raise ConflictError(
            f"lost property {code} is retained until {row['retention_until']};"
            " it cannot be disposed of early"
        )
    institution = fetch_institution(db, str(row["institution_code"]))
    witness = v.optional_text(witness_ref, "witness reference", 64)
    if int(institution["safeguarding_required"]):
        if not witness:
            raise ConflictError("safeguarding disposal requires a witness reference")
        if witness == actor:
            raise ConflictError("the witness must be a second person, not the actor")
    db.execute(
        "UPDATE careedu_lost_property SET disposed_on = ?, disposal_method = ?,"
        " witness_ref = ? WHERE id = ?",
        (day.isoformat(), target, witness, row["id"]),
    )
    record_status_change(
        db, actor, "careedu_lost_property", "careedu_lost_property", code, row, target
    )
    return get_lost_property(db, code)


def retention_due(db: Database, as_of: str, limit: int = 500) -> list[Row]:
    """Held property whose retention has run out, ready for a decision."""
    day = v.parse_date(as_of, "as-of date")
    v.require_int(limit, "limit", 1, 10000)
    rows = db.query(
        _SELECT + " WHERE l.status = 'held' AND l.retention_until <= ?"
        " ORDER BY l.retention_until, l.code LIMIT ?",
        (day.isoformat(), limit),
    )
    for row in rows:
        row["days_past_retention"] = (
            day - v.parse_date(str(row["retention_until"]), "retention date")
        ).days
    return rows
