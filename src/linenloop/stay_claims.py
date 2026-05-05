"""Damage and loss claims: charging occupants for what vanished.

Sheets go missing from lodges and towels from ensuite rooms;
a claim names the unit, the occupancy it belongs to -- exactly
one booking or term contract, never both and never neither, so
the charge always has someone to land on -- the item where one
is known, and an exact quantity times unit charge. Money moves
only through second-person decisions: whoever reported a claim
never approves, waives or rejects it, and whoever approved it
never settles it, so no single pair of hands can invent a loss
and collect it. A settled or waived claim is final; its history
stays readable for the next dispute.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.items import get_item
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_second_person,
    stamp,
)
from linenloop.stay_bookings import get_booking
from linenloop.stay_common import require_cents, require_count
from linenloop.stay_properties import get_unit
from linenloop.stay_terms import get_term_contract

CLAIM_STATUSES = ("reported", "approved", "rejected", "waived", "settled")
_CLAIM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "reported": ("approved", "rejected", "waived"),
    "approved": ("settled", "waived"),
    "rejected": (),
    "waived": (),
    "settled": (),
}
_CLAIM_SELECT = (
    "SELECT x.*, u.code AS unit_code, p.code AS property_code,"
    " b.code AS booking_code, t.code AS term_contract_code,"
    " i.code AS item_code FROM stay_damage_claims x"
    " JOIN stay_units u ON u.id = x.unit_id"
    " JOIN stay_properties p ON p.id = u.property_id"
    " LEFT JOIN stay_bookings b ON b.id = x.booking_id"
    " LEFT JOIN stay_term_contracts t ON t.id = x.term_contract_id"
    " LEFT JOIN items i ON i.id = x.item_id"
)


@mutation
def add_claim(
    db: Database,
    actor: str,
    code: str,
    unit_code: str,
    description: str,
    unit_charge_cents: int,
    quantity: int = 1,
    booking_code: str = "",
    term_contract_code: str = "",
    item_code: str = "",
) -> Row:
    """Report damage or loss against exactly one occupancy."""
    unit = get_unit(db, unit_code)
    if unit["status"] == "retired":
        raise StateError(f"stay unit {unit_code} is retired; it takes no new claims")
    booking_ref = booking_code.strip()
    term_ref = term_contract_code.strip()
    if bool(booking_ref) == bool(term_ref):
        raise ValidationError("a claim names exactly one occupancy: --booking or --term-contract")
    booking_id: int | None = None
    term_id: int | None = None
    if booking_ref:
        booking = get_booking(db, booking_ref)
        if int(booking["unit_id"]) != int(unit["id"]):
            raise ValidationError(
                f"booking {booking_ref} is for unit {booking['unit_code']}, not {unit_code}"
            )
        if booking["status"] in ("cancelled", "no_show"):
            raise StateError(
                f"booking {booking_ref} is {booking['status']}; nobody occupied the unit"
            )
        booking_id = int(booking["id"])
    if term_ref:
        term = get_term_contract(db, term_ref)
        if int(term["unit_id"]) != int(unit["id"]):
            raise ValidationError(
                f"term contract {term_ref} is for unit {term['unit_code']}, not {unit_code}"
            )
        if term["status"] == "cancelled":
            raise StateError(f"term contract {term_ref} is cancelled; nobody occupied the unit")
        term_id = int(term["id"])
    item_id: int | None = None
    if item_code.strip():
        item_id = int(get_item(db, item_code.strip())["id"])
    qty = require_count(quantity, "quantity", 1, 1000)
    charge = require_cents(unit_charge_cents, "unit charge cents", 1)
    code = v.require_code(code, "claim code")
    create_coded(
        db,
        actor,
        "stay_damage_claims",
        "stay_damage_claim",
        "damage claim",
        {
            "code": code,
            "unit_id": int(unit["id"]),
            "booking_id": booking_id,
            "term_contract_id": term_id,
            "item_id": item_id,
            "description": v.require_text(description, "claim description", 500),
            "quantity": qty,
            "unit_charge_cents": charge,
            "total_cents": qty * charge,
            "created_by": actor,
            "created_at": stamp(),
        },
    )
    return get_claim(db, code)


def get_claim(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _CLAIM_SELECT, code, "damage claim")


def list_claims(
    db: Database,
    status: str | None = None,
    unit_code: str | None = None,
    limit: int = 500,
) -> list[Row]:
    cleaned = v.check_listing(limit, status, CLAIM_STATUSES)
    return list_select(
        db,
        _CLAIM_SELECT,
        "x.id",
        limit,
        ("x.status", cleaned),
        ("u.code", unit_code or None),
    )


@mutation
def move_claim(db: Database, actor: str, code: str, status: str, on: str = "") -> Row:
    """Decide or settle a claim; every step is a second person."""
    claim = get_claim(db, code)
    target = status.strip().lower()
    if target not in CLAIM_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(CLAIM_STATUSES)}: {status!r}")
    if not on:
        raise ValidationError(f"moving a claim to {target} needs an --on date")
    day = v.parse_date(on, "decided on").isoformat()
    extra: dict[str, object] = {}
    if target in ("approved", "rejected", "waived"):
        require_second_person(actor, str(claim["created_by"]), f"deciding claim {code}")
        if claim["status"] == "approved" and target == "waived":
            require_second_person(actor, str(claim["decided_by"]), f"waiving claim {code}")
        # Waiving an approved claim keeps the approval stamp: who
        # approved it stays on the record, the waiver is audited.
        if claim["status"] == "reported":
            extra = {"decided_by": actor, "decided_on": day}
    elif target == "settled":
        require_second_person(actor, str(claim["decided_by"]), f"settling claim {code}")
        require_second_person(actor, str(claim["created_by"]), f"settling claim {code}")
        if day < str(claim["decided_on"]):
            raise ValidationError("a claim cannot settle before it was approved")
        extra = {"settled_by": actor, "settled_on": day}
    move_status(
        db,
        actor,
        "stay_damage_claims",
        "stay_damage_claim",
        "damage claim",
        claim,
        status,
        _CLAIM_TRANSITIONS,
        extra=extra,
    )
    return get_claim(db, code)
