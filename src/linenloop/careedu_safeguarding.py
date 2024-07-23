"""Safeguarding-aware workflows: collectors, handovers, access log.

Resident property leaves only to an authorised collector, inside the
collector's validity window, with a second person witnessing when
the institution requires safeguarding. Every access to a person's
records can be logged with a reason. Honest limit, repeated from
:mod:`linenloop.careedu_common`: collector references, witnesses and
actors are attribution recorded by the operator, not authentication
of the people named. The value is the trail, not proof of identity.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.careedu_access import log_access
from linenloop.careedu_collections import get_collection
from linenloop.careedu_common import (
    date_range,
    fetch_coded,
    fetch_institution,
    fetch_person,
    insert_coded,
    require_active,
    require_strict_int,
)
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import check_transition, list_select, record_status_change

RELATIONSHIPS = ("family", "staff", "advocate", "guardian", "courier", "self")
COLLECTOR_STATUSES = ("active", "revoked")
_SELECT = (
    "SELECT c.*, i.code AS institution_code, p.code AS person_code"
    " FROM careedu_collectors c JOIN careedu_institutions i ON i.id = c.institution_id"
    " LEFT JOIN careedu_people p ON p.id = c.person_id"
)
_HANDOVER_SELECT = (
    "SELECT h.*, c.code AS collection_code, col.code AS collector_code"
    " FROM careedu_handovers h JOIN careedu_collections c ON c.id = h.collection_id"
    " JOIN careedu_collectors col ON col.id = h.collector_id"
)


@mutation
def add_collector(
    db: Database,
    actor: str,
    code: str,
    institution_code: str,
    person_code: str,
    collector_ref: str,
    relationship: str,
    valid_from: str,
    valid_to: str,
) -> Row:
    """Authorise a collector, for one person or (blank person) the institution."""
    code = v.require_code(code)
    institution = fetch_institution(db, institution_code)
    require_active(institution, "institution", institution_code)
    person_id: int | None = None
    if person_code:
        person = fetch_person(db, person_code)
        if int(person["institution_id"]) != int(institution["id"]):
            raise ConflictError(f"person {person_code} is not at institution {institution_code}")
        person_id = int(person["id"])
    starts, ends = date_range(valid_from, valid_to, "collector validity")
    insert_coded(
        db,
        actor,
        "careedu_collectors",
        "careedu_collector",
        code,
        {
            "institution_id": int(institution["id"]),
            "person_id": person_id,
            "collector_ref": v.require_code(collector_ref, "collector reference"),
            "relationship": v.require_choice(relationship, RELATIONSHIPS, "relationship"),
            "valid_from": starts.isoformat(),
            "valid_to": ends.isoformat(),
        },
    )
    return get_collector(db, code)


def get_collector(db: Database, code: str) -> Row:
    return fetch_coded(db, "careedu_collectors", code, "collector", _SELECT + " WHERE c.code = ?")


def list_collectors(
    db: Database, institution_code: str | None = None, status: str | None = None, limit: int = 500
) -> list[Row]:
    institution_id = (
        int(fetch_institution(db, institution_code)["id"]) if institution_code else None
    )
    checked = v.check_listing(limit, status, COLLECTOR_STATUSES)
    return list_select(
        db, _SELECT, "c.code", limit, ("c.status", checked), ("c.institution_id", institution_id)
    )


@mutation
def revoke_collector(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    day = v.parse_date(on, "revoked date")
    collector = get_collector(db, code)
    check_transition(
        str(collector["status"]),
        "revoked",
        {"active": ("revoked",), "revoked": ()},
        "collector",
        code,
    )
    db.execute(
        "UPDATE careedu_collectors SET revoked_on = ?, revoke_reason = ? WHERE id = ?",
        (day.isoformat(), v.require_text(reason, "revoke reason"), collector["id"]),
    )
    record_status_change(
        db, actor, "careedu_collectors", "careedu_collector", code, collector, "revoked"
    )
    return get_collector(db, code)


def require_authorised_collector(
    db: Database, collector_code: str, institution_id: int, person_id: int | None, on: date
) -> Row:
    """The collector must be active, in window, and scoped to this property."""
    collector = get_collector(db, collector_code)
    if str(collector["status"]) != "active":
        raise ConflictError(f"collector {collector_code} is {collector['status']}")
    if int(collector["institution_id"]) != institution_id:
        raise ConflictError(f"collector {collector_code} is authorised at another institution")
    if collector["person_id"] is not None and (
        person_id is None or int(collector["person_id"]) != person_id
    ):
        raise ConflictError(f"collector {collector_code} is authorised for a different person")
    if not (str(collector["valid_from"]) <= on.isoformat() <= str(collector["valid_to"])):
        raise ConflictError(
            f"collector {collector_code} is not authorised on {on.isoformat()}"
            f" (valid {collector['valid_from']} to {collector['valid_to']})"
        )
    return collector


@mutation
def add_handover(
    db: Database,
    actor: str,
    code: str,
    collection_code: str,
    collector_code: str,
    witness_ref: str,
    pieces_returned: int,
    handed_on: str,
) -> Row:
    """Hand ready property to an authorised collector, pieces counted.

    Two-person rule: where the institution requires safeguarding, a
    witness distinct from both actor and collector must be named.
    Partial handovers leave the collection ``ready`` with the balance
    outstanding; the final piece returns it and frees its garments.
    """
    code = v.require_code(code)
    collection = get_collection(db, collection_code)
    if str(collection["status"]) != "ready":
        raise StateError(
            f"collection {collection_code} is {collection['status']}, not ready for handover"
        )
    day = v.parse_date(handed_on, "handover date")
    if day < v.parse_date(str(collection["collected_on"]), "collected date"):
        raise ConflictError("handover date is before the collection date")
    person_id = int(collection["person_id"]) if collection["person_id"] is not None else None
    collector = require_authorised_collector(
        db, collector_code, int(collection["institution_id"]), person_id, day
    )
    institution = fetch_institution(db, str(collection["institution_code"]))
    witness = v.optional_text(witness_ref, "witness reference", 64)
    if int(institution["safeguarding_required"]):
        if not witness:
            raise ConflictError(
                "this institution requires safeguarding: a witness reference is required"
            )
        if witness in (actor, str(collector["collector_ref"])):
            raise ConflictError("the witness must be a second person, not the actor or collector")
    pieces = require_strict_int(pieces_returned, "pieces returned", 1, 100000)
    if pieces > int(collection["pieces_outstanding"]):
        raise ConflictError(
            f"returning {pieces} pieces against {collection['pieces_outstanding']} outstanding"
        )
    insert_coded(
        db,
        actor,
        "careedu_handovers",
        "careedu_handover",
        code,
        {
            "collection_id": int(collection["id"]),
            "collector_id": int(collector["id"]),
            "witness_ref": witness,
            "pieces_returned": pieces,
            "handed_on": day.isoformat(),
        },
    )
    if pieces == int(collection["pieces_outstanding"]):
        db.execute(
            "UPDATE careedu_collections SET status = 'returned', returned_on = ? WHERE id = ?",
            (day.isoformat(), collection["id"]),
        )
        db.audit(
            actor,
            "careedu_collection.status",
            "careedu_collection",
            int(collection["id"]),
            {"code": collection_code, "from": "ready", "to": "returned"},
        )
        db.execute(
            "UPDATE careedu_garments SET status = 'returned' WHERE id IN"
            " (SELECT garment_id FROM careedu_collection_items"
            " WHERE collection_id = ? AND garment_id IS NOT NULL)",
            (collection["id"],),
        )
    log_access(
        db,
        actor,
        int(collection["institution_id"]),
        person_id,
        "handover",
        f"handover {code}",
        day,
    )
    return fetch_coded(
        db, "careedu_handovers", code, "handover", _HANDOVER_SELECT + " WHERE h.code = ?"
    )
