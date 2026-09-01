"""Booking lifecycle: confirm, cancel, dispatch, return.

Reservation and pricing live in :mod:`linenloop.attire_bookings`;
this module walks a reserved hire through its life. Confirmation
demands the deposit actually held, to the cent. Cancellation
before dispatch refunds member credits and any held deposit whole,
because the customer gave the rail back in time to resell it.
Dispatch demands the pieces physically on the rail and, for an
ensemble, complete -- every required piece fit -- inside the hire
dates. Return stamps lateness at a tenth of replacement value per
day, capped at replacement itself, and queues cleaning piece by
piece, which is what the next booking's buffer is buying time for.
Settlement is separate, in :mod:`linenloop.attire_deposits`,
because it reconciles money rather than moving garments.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_bookings import (
    BOOKING_TRANSITIONS,
    booking_detail,
    booking_garment_ids,
    deposit_totals,
    get_booking,
)
from linenloop.attire_cleaning import queue_cleaning
from linenloop.attire_common import CHILD_TABLES, late_fee_cents
from linenloop.attire_ensembles import completeness
from linenloop.attire_garments import require_hireable
from linenloop.attire_members import refund_credits
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import child_inserter, move_status, row_by_id

_insert_entry = child_inserter(CHILD_TABLES)


@mutation
def confirm_booking(db: Database, actor: str, code: str, on: str) -> Row:
    """Confirm a reservation once its deposit is actually held."""
    booking = get_booking(db, code)
    day = v.parse_date(on, "confirmed on")
    if day > date.fromisoformat(str(booking["starts_on"])):
        raise StateError(f"booking {code} cannot confirm after it starts")
    totals = deposit_totals(db, int(booking["id"]))
    if totals["held"] != int(booking["deposit_cents"]):
        raise ConflictError(
            f"booking {code} needs a held deposit of {booking['deposit_cents']} cents;"
            f" held so far {totals['held']}"
        )
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "confirmed",
        BOOKING_TRANSITIONS,
    )
    return booking_detail(db, code)


@mutation
def cancel_booking(db: Database, actor: str, code: str, on: str, reason: str) -> Row:
    """Cancel before dispatch: credits back, deposit refunded whole."""
    booking = get_booking(db, code)
    day = v.parse_date(on, "cancelled on")
    cleaned_reason = v.require_text(reason, "cancellation reason")
    if booking["status"] not in ("reserved", "confirmed"):
        raise StateError(f"booking {code} is {booking['status']}; it cannot cancel now")
    totals = deposit_totals(db, int(booking["id"]))
    if totals["balance"] > 0:
        _insert_entry(
            db,
            "attire_deposit_entries",
            {
                "booking_id": booking["id"],
                "kind": "refunded",
                "amount_cents": totals["balance"],
                "on_date": day.isoformat(),
                "actor": actor,
                "note": cleaned_reason,
            },
        )
    if booking["member_id"] is not None:
        refund_credits(db, int(booking["member_id"]), int(booking["credits_used_cents"]))
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "cancelled",
        BOOKING_TRANSITIONS,
        detail={
            "code": code,
            "from": booking["status"],
            "to": "cancelled",
            "reason": cleaned_reason,
            "on": day.isoformat(),
        },
    )
    return booking_detail(db, code)


@mutation
def dispatch_booking(db: Database, actor: str, code: str, on: str) -> Row:
    """Hand the pieces over: complete, on the rail, inside the hire."""
    booking = get_booking(db, code)
    day = v.parse_date(on, "dispatched on")
    starts = date.fromisoformat(str(booking["starts_on"]))
    ends = date.fromisoformat(str(booking["ends_on"]))
    if not starts <= day <= ends:
        raise StateError(f"booking {code} dispatches inside {starts} to {ends}, not {day}")
    if booking["ensemble_id"] is not None:
        report = completeness(db, str(booking["ensemble_code"]))
        if not report["complete"]:
            raise ConflictError(
                f"ensemble {booking['ensemble_code']} is incomplete; blocking pieces:"
                f" {', '.join(report['blocking_pieces']) or 'none fit'}"
            )
    for garment_id in booking_garment_ids(db, booking):
        garment = row_by_id(db, "attire_garments", garment_id)
        require_hireable(garment)
        if garment["status"] != "available":
            raise ConflictError(
                f"garment {garment['code']} is {garment['status']}, not on the rail"
            )
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "dispatched",
        BOOKING_TRANSITIONS,
        extra={"dispatched_on": day.isoformat()},
    )
    for garment_id in booking_garment_ids(db, booking):
        db.execute("UPDATE attire_garments SET status = 'hired' WHERE id = ?", (garment_id,))
    return booking_detail(db, code)


@mutation
def return_booking(db: Database, actor: str, code: str, on: str) -> Row:
    """Take the pieces back, stamp lateness, queue the cleaning."""
    booking = get_booking(db, code)
    day = v.parse_date(on, "returned on")
    if booking["status"] != "dispatched":
        raise StateError(f"booking {code} is {booking['status']}; only dispatched hires return")
    if day < date.fromisoformat(str(booking["dispatched_on"])):
        raise ValidationError("returned on must not be before dispatched on")
    ends = date.fromisoformat(str(booking["ends_on"]))
    late_days = max(0, (day - ends).days)
    fee = late_fee_cents(late_days, int(booking["replacement_cents"]))
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "returned",
        BOOKING_TRANSITIONS,
        extra={
            "returned_on": day.isoformat(),
            "late_days": late_days,
            "late_fee_cents": fee,
        },
        detail={
            "code": code,
            "from": "dispatched",
            "to": "returned",
            "late_days": late_days,
            "late_fee_cents": fee,
        },
    )
    for garment_id in booking_garment_ids(db, booking):
        garment = row_by_id(db, "attire_garments", garment_id)
        db.execute("UPDATE attire_garments SET status = 'cleaning' WHERE id = ?", (garment_id,))
        garment["status"] = "cleaning"
        queue_cleaning(db, actor, garment, int(booking["id"]), code, day)
    return booking_detail(db, code)
