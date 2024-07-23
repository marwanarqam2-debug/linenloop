"""People: residents, pupils and students as synthetic codes.

A person is a code, a house and room code, and a billing split --
never a name or other personal data. Bags and named garments live
in :mod:`linenloop.careedu_garments`.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.careedu_common import (
    date_range,
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    require_active,
    require_bps,
    require_strict_int,
    set_coded_status,
)
from linenloop.careedu_institutions import get_house
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError
from linenloop.records import list_select

PERSON_KINDS = ("resident", "pupil", "student")
PERSON_STATUSES = ("active", "suspended", "left")
BILLING_MODES = ("institution", "self", "split")
_PERSON_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "left"),
    "suspended": ("active", "left"),
    "left": (),
}
_SELECT = (
    "SELECT p.*, i.code AS institution_code, h.code AS house_code"
    " FROM careedu_people p JOIN careedu_institutions i ON i.id = p.institution_id"
    " LEFT JOIN careedu_houses h ON h.id = p.house_id"
)


def _split_for_mode(mode: str, split_bps: int) -> int:
    """The person share must agree with the stated billing mode exactly."""
    require_bps(split_bps, "split basis points")
    if mode == "institution" and split_bps != 0:
        raise ConflictError("institution billing means a person split of 0 bps")
    if mode == "self" and split_bps != 10000:
        raise ConflictError("self billing means a person split of 10000 bps")
    if mode == "split" and split_bps in (0, 10000):
        raise ConflictError("split billing needs a person split strictly between 0 and 10000 bps")
    return split_bps


@mutation
def add_person(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    kind: str,
    house_code: str,
    room_code: str,
    billing_mode: str,
    split_bps: int,
    joined_on: str,
) -> Row:
    """Register a resident/pupil/student code at an institution.

    House occupancy is checked against stated capacity in the same
    transaction, so the last bed cannot be promised twice.
    """
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    house_id: int | None = None
    if house_code:
        house = get_house(db, house_code)
        if int(house["institution_id"]) != int(institution["id"]):
            raise ConflictError(f"house {house_code} is not at institution {institution_code}")
        if str(house["status"]) != "active":
            raise ConflictError(f"house {house_code} is {house['status']}, not active")
        if int(house["free_places"]) <= 0:
            raise ConflictError(f"house {house_code} is at capacity {house['capacity_people']}")
        house_id = int(house["id"])
    mode = v.require_choice(billing_mode, BILLING_MODES, "billing mode")
    insert_coded(
        db,
        actor,
        "careedu_people",
        "careedu_person",
        code,
        {
            "institution_id": int(institution["id"]),
            "house_id": house_id,
            "kind": v.require_choice(kind, PERSON_KINDS, "person kind"),
            "room_code": v.optional_text(room_code, "room code", 32),
            "billing_mode": mode,
            "split_bps": _split_for_mode(mode, require_strict_int(split_bps, "split bps")),
            "joined_on": v.parse_date(joined_on, "joined date").isoformat(),
        },
    )
    return get_person(db, code)


def get_person(db: Database, code: str) -> Row:
    return fetch_coded(db, "careedu_people", code, "person", _SELECT + " WHERE p.code = ?")


def list_people(
    db: Database,
    institution_code: str | None = None,
    status: str | None = None,
    limit: int = 500,
) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    checked = v.check_listing(limit, status, PERSON_STATUSES)
    return list_select(
        db, _SELECT, "p.code", limit, ("p.status", checked), ("p.institution_id", institution_id)
    )


@mutation
def set_person_status(db: Database, actor: str, code: str, status: str, on: str) -> Row:
    """Suspend, reactivate or record leaving; leaving is blocked by open work."""
    day = v.parse_date(on, "status date")
    person = fetch_person(db, code)
    if v.require_choice(status, PERSON_STATUSES, "status") == "left":
        if day < v.parse_date(str(person["joined_on"]), "joined date"):
            raise ConflictError(f"person {code} cannot leave before joining")
        open_coll = db.query_one(
            "SELECT COUNT(*) AS n FROM careedu_collections WHERE person_id = ?"
            " AND status NOT IN ('returned', 'cancelled')",
            (person["id"],),
        )
        if open_coll and int(open_coll["n"]):
            raise ConflictError(f"person {code} has open collection(s); return them first")
        open_charges = db.query_one(
            "SELECT COUNT(*) AS n FROM careedu_charges WHERE person_id = ? AND status = 'open'"
            " AND person_cents > 0",
            (person["id"],),
        )
        if open_charges and int(open_charges["n"]):
            raise ConflictError(f"person {code} has open personal charge(s)")
    extra = {"left_on": day.isoformat()} if status == "left" else None
    set_coded_status(
        db,
        actor,
        "careedu_people",
        "careedu_person",
        code,
        status,
        PERSON_STATUSES,
        _PERSON_TRANSITIONS,
        extra=extra,
    )
    return get_person(db, code)


def person_period_chargeable(person: Row, starts_on: str, ends_on: str) -> None:
    """A charge period must overlap the person's stay, not precede it."""
    start, _end = date_range(starts_on, ends_on, "charge period")
    if start < v.parse_date(str(person["joined_on"]), "joined date"):
        raise ConflictError("charge period starts before the person joined")
