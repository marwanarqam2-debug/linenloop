"""Damage assessment: graded charges, second-person approval.

Damage found on return is assessed against the booking and the
specific garment, graded minor, moderate, major or write-off, and
charged as fixed basis points of that garment's replacement value
-- the grade is the judgement, the arithmetic is not negotiable at
the counter. Approval is where the money moves: above the
threshold in :mod:`linenloop.attire_common` the approver must be a
second person, because the assessor who found the tear should not
also be the one who bills a large sum for it. Approved damage
downgrades the garment's condition immediately, and a write-off
retires it, so the catalogue never offers a piece the damage
ledger has already condemned. Rejection needs a reason and leaves
condition untouched; settlement waits for every assessment to be
decided one way or the other.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_bookings import booking_garment_ids, get_booking
from linenloop.attire_common import (
    DAMAGE_GRADES,
    DAMAGE_SECOND_PERSON_CENTS,
    damage_charge_cents,
    worse_condition,
)
from linenloop.attire_garments import get_garment
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)

DAMAGE_STATUSES = ("assessed", "approved", "rejected")
_DAMAGE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "assessed": ("approved", "rejected"),
    "approved": (),
    "rejected": (),
}
_SELECT = (
    "SELECT x.*, b.code AS booking_code, g.code AS garment_code"
    " FROM attire_damage x JOIN attire_bookings b ON b.id = x.booking_id"
    " JOIN attire_garments g ON g.id = x.garment_id"
)


@mutation
def add_damage(
    db: Database,
    actor: str,
    code: str,
    booking_code: str,
    garment_code: str,
    grade: str,
    assessed_on: str,
    *,
    note: str = "",
) -> Row:
    """Assess damage on a dispatched or returned hire, graded exact."""
    code = v.require_code(code, "damage code")
    booking = get_booking(db, booking_code)
    if booking["status"] not in ("dispatched", "returned"):
        raise StateError(
            f"booking {booking_code} is {booking['status']}; damage assesses"
            " on a dispatched or returned hire"
        )
    garment = get_garment(db, garment_code)
    if int(garment["id"]) not in booking_garment_ids(db, booking):
        raise ConflictError(f"garment {garment_code} is not part of booking {booking_code}")
    checked_grade = v.require_choice(grade, DAMAGE_GRADES, "damage grade")
    assessed = v.parse_date(assessed_on, "assessed on")
    if assessed < date.fromisoformat(str(booking["dispatched_on"])):
        raise StateError("damage cannot be assessed before dispatch")
    charge = damage_charge_cents(checked_grade, int(garment["replacement_cents"]))
    create_coded(
        db,
        actor,
        "attire_damage",
        "attire_damage",
        "damage assessment",
        {
            "code": code,
            "booking_id": booking["id"],
            "garment_id": garment["id"],
            "grade": checked_grade,
            "charge_cents": charge,
            "assessed_by": actor,
            "assessed_on": assessed.isoformat(),
            "note": v.optional_text(note, "damage note"),
            "created_by": actor,
            "created_at": stamp(),
        },
        detail={"code": code, "grade": checked_grade, "charge_cents": charge},
    )
    return get_damage(db, code)


def get_damage(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SELECT, code, "damage assessment")


def list_damage(
    db: Database,
    status: str | None = None,
    booking_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, DAMAGE_STATUSES)
    booking_id: int | None = None
    if booking_code:
        booking_id = int(get_booking(db, booking_code)["id"])
    return list_select(
        db, _SELECT, "x.code", limit, ("x.status", cleaned), ("x.booking_id", booking_id)
    )


@mutation
def approve_damage(db: Database, actor: str, code: str, on: str) -> Row:
    """Approve a charge; large ones need a second person.

    The garment's condition drops with the approval, and a
    write-off retires the piece outright. If cleaning is still
    queued for a written-off garment it stays queued -- the queue
    report will surface it, and failing that job is the honest
    close-out -- but the piece can never be promised again.
    """
    damage = get_damage(db, code)
    day = v.parse_date(on, "approved on")
    if day < date.fromisoformat(str(damage["assessed_on"])):
        raise StateError("damage cannot be approved before it was assessed")
    if int(damage["charge_cents"]) > DAMAGE_SECOND_PERSON_CENTS:
        require_second_person(actor, str(damage["assessed_by"]), "damage approval")
    garment = get_garment(db, str(damage["garment_code"]))
    move_status(
        db,
        actor,
        "attire_damage",
        "attire_damage",
        "damage assessment",
        damage,
        "approved",
        _DAMAGE_TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat()},
    )
    new_condition = worse_condition(str(garment["condition_grade"]), str(damage["grade"]))
    if damage["grade"] == "write_off":
        db.execute(
            "UPDATE attire_garments SET condition_grade = ?, status = 'retired' WHERE id = ?",
            (new_condition, garment["id"]),
        )
    elif damage["grade"] == "major" and garment["status"] == "available":
        db.execute(
            "UPDATE attire_garments SET condition_grade = ?, status = 'repair' WHERE id = ?",
            (new_condition, garment["id"]),
        )
    else:
        db.execute(
            "UPDATE attire_garments SET condition_grade = ? WHERE id = ?",
            (new_condition, garment["id"]),
        )
    audit_row(
        db,
        actor,
        "attire_damage.approve",
        "attire_damage",
        int(damage["id"]),
        {
            "code": code,
            "charge_cents": damage["charge_cents"],
            "garment": damage["garment_code"],
            "condition_grade": new_condition,
        },
    )
    return get_damage(db, code)


@mutation
def reject_damage(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    """Reject an assessment with a reason; condition is untouched."""
    damage = get_damage(db, code)
    day = v.parse_date(on, "rejected on")
    cleaned_reason = v.require_text(reason, "rejection reason")
    if day < date.fromisoformat(str(damage["assessed_on"])):
        raise StateError("damage cannot be rejected before it was assessed")
    move_status(
        db,
        actor,
        "attire_damage",
        "attire_damage",
        "damage assessment",
        damage,
        "rejected",
        _DAMAGE_TRANSITIONS,
        extra={"approved_by": actor, "approved_on": day.isoformat(), "note": cleaned_reason},
        detail={"code": code, "from": "assessed", "to": "rejected", "reason": cleaned_reason},
    )
    return get_damage(db, code)
