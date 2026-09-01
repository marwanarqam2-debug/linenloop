"""The deposit ledger: held, applied, refunded, forfeited.

A deposit is not a balance somebody edits; it is a ledger of
dated, actored entries whose balance is always derived and can
never go negative, because every outgoing entry is checked against
what is actually held. Holding is exact -- the full deposit due,
once -- so confirmation means the money is really there. At
settlement the held amount is applied to late and approved damage
charges first and the remainder refunded; charges beyond the
deposit become an explicit extra-due figure rather than a negative
refund. A no-show forfeits a stated amount and refunds the rest,
so forfeiture is a decision with a number, not a disappearance.
Each kind appears at most once per booking, which keeps the ledger
readable at a glance and reconciliation a four-number check.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.attire_bookings import (
    BOOKING_TRANSITIONS,
    booking_detail,
    deposit_totals,
    get_booking,
)
from linenloop.attire_common import CHILD_TABLES, require_cents
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import audit_row, child_inserter, move_status

DEPOSIT_KINDS = ("held", "applied", "refunded", "forfeited")
_insert_entry = child_inserter(CHILD_TABLES)


def _record(
    db: Database, actor: str, booking: Row, kind: str, amount: int, on: date, note: str
) -> None:
    """Append one ledger entry, refusing to overdraw the deposit."""
    if amount <= 0:
        return
    totals = deposit_totals(db, int(booking["id"]))
    if kind != "held" and amount > totals["balance"]:
        raise ConflictError(
            f"deposit {kind} of {amount} exceeds the held balance {totals['balance']}"
        )
    _insert_entry(
        db,
        "attire_deposit_entries",
        {
            "booking_id": booking["id"],
            "kind": kind,
            "amount_cents": amount,
            "on_date": on.isoformat(),
            "actor": actor,
            "note": note,
        },
    )
    audit_row(
        db,
        actor,
        f"attire_deposit.{kind}",
        "attire_booking",
        int(booking["id"]),
        {"code": booking["code"], "amount_cents": amount, "on": on.isoformat()},
    )


@mutation
def hold_deposit(db: Database, actor: str, booking_code: str, amount_cents: int, on: str) -> Row:
    """Hold the exact deposit due for a reserved booking, once."""
    booking = get_booking(db, booking_code)
    day = v.parse_date(on, "held on")
    if booking["status"] != "reserved":
        raise StateError(
            f"booking {booking_code} is {booking['status']}; deposits hold while reserved"
        )
    if day > date.fromisoformat(str(booking["starts_on"])):
        raise StateError(f"deposit for {booking_code} must be held by the hire start")
    amount = require_cents(amount_cents, "deposit amount", 1)
    if amount != int(booking["deposit_cents"]):
        raise ConflictError(
            f"deposit due is exactly {booking['deposit_cents']} cents, not {amount}"
        )
    if deposit_totals(db, int(booking["id"]))["held"] > 0:
        raise ConflictError(f"booking {booking_code} already holds a deposit")
    _record(db, actor, booking, "held", amount, day, "deposit held")
    return booking_detail(db, booking_code)


def deposit_ledger(db: Database, booking_code: str) -> Row:
    """Entries in order with totals and the derived balance."""
    booking = get_booking(db, booking_code)
    entries = db.query(
        "SELECT kind, amount_cents, on_date, actor, note FROM attire_deposit_entries"
        " WHERE booking_id = ? ORDER BY id",
        (booking["id"],),
    )
    totals = deposit_totals(db, int(booking["id"]))
    return {
        "booking_code": booking_code,
        "booking_status": booking["status"],
        "deposit_cents": int(booking["deposit_cents"]),
        "entries": entries,
        **{f"{kind}_cents": amount for kind, amount in totals.items()},
        "reconciled": totals["balance"] >= 0,
    }


def approved_damage_cents(db: Database, booking_id: int) -> int:
    row = db.query_one(
        "SELECT COALESCE(SUM(charge_cents), 0) AS total FROM attire_damage"
        " WHERE booking_id = ? AND status = 'approved'",
        (booking_id,),
    )
    return int(row["total"]) if row else 0


@mutation
def settle_booking(db: Database, actor: str, booking_code: str, on: str) -> Row:
    """Reconcile a returned hire: charges, deposit, extra due.

    Settlement refuses while a damage assessment is undecided --
    settling around it would refund money the damage may claim.
    Charges are late fee plus approved damage, applied against the
    held deposit first; the remainder refunds, and any shortfall
    is stamped as extra due so the counter chases a named figure.
    """
    booking = get_booking(db, booking_code)
    day = v.parse_date(on, "settled on")
    if booking["status"] != "returned":
        raise StateError(
            f"booking {booking_code} is {booking['status']}; only returned hires settle"
        )
    if day < date.fromisoformat(str(booking["returned_on"])):
        raise StateError("settlement cannot predate the return")
    undecided = db.query_one(
        "SELECT COUNT(*) AS n FROM attire_damage WHERE booking_id = ? AND status = 'assessed'",
        (booking["id"],),
    )
    if undecided and int(undecided["n"]) > 0:
        raise ConflictError(
            f"booking {booking_code} has {undecided['n']} undecided damage assessment(s)"
        )
    charges = int(booking["late_fee_cents"]) + approved_damage_cents(db, int(booking["id"]))
    balance = deposit_totals(db, int(booking["id"]))["balance"]
    applied = min(balance, charges)
    refunded = balance - applied
    extra_due = charges - applied
    _record(db, actor, booking, "applied", applied, day, "applied to late and damage charges")
    _record(db, actor, booking, "refunded", refunded, day, "deposit remainder refunded")
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "settled",
        BOOKING_TRANSITIONS,
        extra={"charges_cents": charges, "extra_due_cents": extra_due},
        detail={
            "code": booking_code,
            "from": "returned",
            "to": "settled",
            "charges_cents": charges,
            "applied_cents": applied,
            "refunded_cents": refunded,
            "extra_due_cents": extra_due,
        },
    )
    return booking_detail(db, booking_code)


@mutation
def no_show_booking(
    db: Database, actor: str, booking_code: str, on: str, forfeit_cents: int
) -> Row:
    """Mark a confirmed hire a no-show, forfeiting a stated amount.

    The forfeit cannot exceed what is held, the remainder refunds,
    and member credits stay spent: the rail was kept empty for a
    customer who never came, which is what the credits bought.
    """
    booking = get_booking(db, booking_code)
    day = v.parse_date(on, "no-show on")
    if booking["status"] != "confirmed":
        raise StateError(
            f"booking {booking_code} is {booking['status']}; only confirmed hires no-show"
        )
    if day <= date.fromisoformat(str(booking["starts_on"])):
        raise StateError("a no-show is declared after the hire start date")
    forfeit = require_cents(forfeit_cents, "forfeit amount", 1)
    balance = deposit_totals(db, int(booking["id"]))["balance"]
    if forfeit > balance:
        raise ConflictError(f"forfeit {forfeit} exceeds the held balance {balance}")
    _record(db, actor, booking, "forfeited", forfeit, day, "no-show forfeit")
    _record(db, actor, booking, "refunded", balance - forfeit, day, "deposit remainder refunded")
    move_status(
        db,
        actor,
        "attire_bookings",
        "attire_booking",
        "booking",
        booking,
        "no_show",
        BOOKING_TRANSITIONS,
        extra={"charges_cents": forfeit, "extra_due_cents": 0},
        detail={
            "code": booking_code,
            "from": "confirmed",
            "to": "no_show",
            "forfeited_cents": forfeit,
        },
    )
    return booking_detail(db, booking_code)
