"""Damage deposits: hold, release and forfeit, reconciling exactly.

The movement ledger is the truth and the booking columns are its
mirror: held is holds minus releases minus forfeits, to the cent,
at all times. A hold may not exceed the required deposit (money
taken beyond the stated requirement is not a deposit, it is a
liability looking for a reason). Release before the collection
count is refused except on a cancelled booking, and even then only
the amount not needed to cover graded charges may leave. Forfeit
is capped at the graded damage, loss and late charges not already
forfeited against -- the deposit answers for harm, never for rent.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.events_bookings import get_booking
from linenloop.events_common import audit, insert_child_row, require_cents, stamp

_HOLDABLE = ("draft", "confirmed", "delivered", "in_progress")


def deposit_movements(db: Database, booking_id: int) -> list[Row]:
    return db.query(
        "SELECT * FROM events_deposit_movements WHERE booking_id = ? ORDER BY id",
        (booking_id,),
    )


def _apply(
    db: Database,
    actor: str,
    booking: Row,
    kind: str,
    amount_cents: int,
    on_date: str,
    reference: str,
    reason: str,
) -> Row:
    amount = require_cents(amount_cents, "amount", 1)
    v.parse_date(on_date, "on")
    reference = v.require_text(reference, "reference", 100)
    insert_child_row(
        db,
        "events_deposit_movements",
        {
            "booking_id": booking["id"],
            "kind": kind,
            "amount_cents": amount,
            "on_date": on_date.strip(),
            "reference": reference,
            "reason": v.optional_text(reason, "reason", 500),
            "actor": actor,
            "created_at": stamp(),
        },
    )
    held = int(booking["deposit_held_cents"])
    released = int(booking["deposit_released_cents"])
    forfeited = int(booking["deposit_forfeited_cents"])
    if kind == "hold":
        held += amount
    elif kind == "release":
        held -= amount
        released += amount
    else:
        held -= amount
        forfeited += amount
    db.execute(
        "UPDATE events_bookings SET deposit_held_cents = ?,"
        " deposit_released_cents = ?, deposit_forfeited_cents = ? WHERE id = ?",
        (held, released, forfeited, booking["id"]),
    )
    audit(
        db,
        actor,
        f"events_deposit.{kind}",
        "events_booking",
        int(booking["id"]),
        {"code": booking["code"], "amount_cents": amount, "reference": reference},
    )
    return deposit_statement(db, str(booking["code"]))


@mutation
def hold_deposit(
    db: Database, actor: str, code: str, amount_cents: int, on_date: str, reference: str
) -> Row:
    """Take deposit money against a booking, up to the requirement."""
    booking = get_booking(db, code)
    if booking["status"] not in _HOLDABLE:
        raise StateError(
            f"booking {code} is {booking['status']}; deposits are held before collection"
        )
    amount = require_cents(amount_cents, "amount", 1)
    room = int(booking["deposit_shortfall_cents"])
    if amount > room:
        raise ValidationError(
            f"hold of {amount} cents exceeds the {room} cents still required for booking {code}"
        )
    return _apply(db, actor, booking, "hold", amount, on_date, reference, "")


def _charges_outstanding(booking: Row) -> int:
    """Graded charges the deposit still answers for, in cents."""
    charges = int(booking["charges_total_cents"])
    return max(0, charges - int(booking["deposit_forfeited_cents"]))


@mutation
def release_deposit(
    db: Database, actor: str, code: str, amount_cents: int, on_date: str, reference: str
) -> Row:
    """Return deposit money not needed to cover graded charges."""
    booking = get_booking(db, code)
    if booking["status"] not in ("draft", "cancelled", "collected", "settled") and not int(
        booking["collection_counted"]
    ):
        raise StateError(
            f"booking {code} has no collection count; the deposit is not releasable yet"
        )
    amount = require_cents(amount_cents, "amount", 1)
    releasable = int(booking["deposit_held_cents"]) - min(
        int(booking["deposit_held_cents"]), _charges_outstanding(booking)
    )
    if booking["status"] in ("draft", "cancelled"):
        releasable = int(booking["deposit_held_cents"])
    if amount > releasable:
        raise ValidationError(
            f"release of {amount} cents exceeds the {releasable} cents releasable"
            f" on booking {code} after graded charges"
        )
    return _apply(db, actor, booking, "release", amount, on_date, reference, "")


@mutation
def forfeit_deposit(
    db: Database,
    actor: str,
    code: str,
    amount_cents: int,
    on_date: str,
    reference: str,
    reason: str,
) -> Row:
    """Apply held deposit to graded charges, capped at those charges."""
    booking = get_booking(db, code)
    if not int(booking["collection_counted"]):
        raise StateError(
            f"booking {code} has no collection count; nothing is graded to forfeit against"
        )
    if not reason.strip():
        raise ValidationError("forfeiting a deposit needs a reason")
    amount = require_cents(amount_cents, "amount", 1)
    cap = min(int(booking["deposit_held_cents"]), _charges_outstanding(booking))
    if amount > cap:
        raise ValidationError(
            f"forfeit of {amount} cents exceeds the {cap} cents of graded charges"
            f" the deposit on booking {code} answers for"
        )
    return _apply(db, actor, booking, "forfeit", amount, on_date, reference, reason)


def deposit_statement(db: Database, code: str) -> dict[str, object]:
    """The ledger and its mirror, with the reconciliation stated."""
    booking = get_booking(db, code)
    movements = deposit_movements(db, int(booking["id"]))
    holds = sum(int(m["amount_cents"]) for m in movements if m["kind"] == "hold")
    releases = sum(int(m["amount_cents"]) for m in movements if m["kind"] == "release")
    forfeits = sum(int(m["amount_cents"]) for m in movements if m["kind"] == "forfeit")
    ledger_held = holds - releases - forfeits
    return {
        "booking_code": code,
        "booking_status": booking["status"],
        "deposit_required_cents": booking["deposit_required_cents"],
        "holds_cents": holds,
        "releases_cents": releases,
        "forfeits_cents": forfeits,
        "ledger_held_cents": ledger_held,
        "deposit_held_cents": booking["deposit_held_cents"],
        "charges_total_cents": booking["charges_total_cents"],
        "charges_outstanding_cents": _charges_outstanding(booking),
        "movements": movements,
        "reconciled": ledger_held == int(booking["deposit_held_cents"])
        and releases == int(booking["deposit_released_cents"])
        and forfeits == int(booking["deposit_forfeited_cents"]),
    }
