"""Post-event settlement: the final account, reconciling exactly.

Settlement is generated from a collected booking's own numbers --
rental snapshot, graded damage, graded loss, window late fees --
as lines that sum to total charges to the cent. The deposit's
forfeited and released amounts are stated beside the charges, and
the balance due is charges minus forfeited deposit: rent is never
paid out of a damage deposit by sleight of hand, it is invoiced.
Finalisation is segregated from generation and requires the
deposit fully resolved (held zero: every cent released or
forfeited), at which point the booking settles.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.events_bookings import get_booking
from linenloop.events_common import audit, create_row, get_row, insert_child_row, stamp

_SELECT = (
    "SELECT x.*, b.code AS booking_code, v.code AS venue_code,"
    " cu.code AS customer_code FROM events_settlements x"
    " JOIN events_bookings b ON b.id = x.booking_id"
    " JOIN events_venues v ON v.id = b.venue_id"
    " JOIN customers cu ON cu.id = b.customer_id"
)


def get_settlement(db: Database, code: str) -> Row:
    row = get_row(db, _SELECT, code, "settlement")
    row["lines"] = db.query(
        "SELECT * FROM events_settlement_lines WHERE settlement_id = ? ORDER BY id",
        (row["id"],),
    )
    charge_lines = sum(
        int(line["amount_cents"])
        for line in row["lines"]
        if line["kind"] in ("rental", "damage", "loss", "late_fee")
    )
    row["reconciled"] = charge_lines == int(row["total_charges_cents"]) and int(
        row["balance_due_cents"]
    ) == int(row["total_charges_cents"]) - int(row["deposit_forfeited_cents"])
    return row


@mutation
def generate_settlement(
    db: Database, actor: str, code: str, booking_code: str, on_date: str
) -> Row:
    """Generate the settlement account for a collected booking."""
    code = v.require_code(code, "settlement code")
    day = v.parse_date(on_date, "on")
    booking = get_booking(db, booking_code)
    if booking["status"] != "collected":
        raise StateError(
            f"booking {booking_code} is {booking['status']}; settlement needs it collected"
        )
    existing = db.query_one(
        "SELECT code FROM events_settlements WHERE booking_id = ?", (booking["id"],)
    )
    if existing:
        raise ConflictError(f"booking {booking_code} already has settlement {existing['code']}")
    rental = int(booking["rental_total_cents"])
    damage = int(booking["damage_charges_cents"])
    loss = int(booking["loss_charges_cents"])
    late = int(booking["late_fees_cents"])
    total = rental + damage + loss + late
    forfeited = int(booking["deposit_forfeited_cents"])
    settlement_id = create_row(
        db,
        actor,
        "events_settlements",
        "events_settlement",
        "settlement",
        {
            "code": code,
            "booking_id": booking["id"],
            "status": "draft",
            "rental_cents": rental,
            "damage_cents": damage,
            "loss_cents": loss,
            "late_fees_cents": late,
            "total_charges_cents": total,
            "deposit_held_cents": booking["deposit_held_cents"],
            "deposit_forfeited_cents": forfeited,
            "deposit_released_cents": booking["deposit_released_cents"],
            "balance_due_cents": total - forfeited,
            "generated_by": actor,
            "generated_on": day.isoformat(),
            "created_at": stamp(),
        },
        {"code": code, "booking": booking_code, "total_charges_cents": total},
    )
    lines = [
        ("rental", f"Linen rental for {booking['title']}", rental),
        ("damage", "Graded damage (minor quarter, major three-quarter replacement)", damage),
        ("loss", "Lost pieces at full replacement", loss),
        ("late_fee", "Window overrun late fees", late),
        ("deposit_forfeit", "Damage deposit forfeited against charges", -forfeited),
        (
            "deposit_release",
            "Damage deposit released to customer",
            -int(booking["deposit_released_cents"]),
        ),
    ]
    for kind, description, amount in lines:
        insert_child_row(
            db,
            "events_settlement_lines",
            {
                "settlement_id": settlement_id,
                "kind": kind,
                "description": description,
                "amount_cents": amount,
            },
        )
    return get_settlement(db, code)


@mutation
def finalise_settlement(db: Database, actor: str, code: str, on_date: str) -> Row:
    """Finalise a settlement and settle its booking.

    The generator may not finalise their own account, and the
    deposit must be fully resolved first -- held zero, every cent
    released or forfeited -- so a settled booking never strands
    customer money. Deposit figures refresh from the booking, so
    movements after generation are stated, not stale.
    """
    day = v.parse_date(on_date, "on")
    settlement = get_settlement(db, code)
    if settlement["status"] != "draft":
        raise StateError(f"settlement {code} is already {settlement['status']}")
    if actor == settlement["generated_by"]:
        raise StateError(
            f"settlement {code} was generated by {actor}; finalisation needs another actor"
        )
    booking = get_booking(db, str(settlement["booking_code"]))
    if int(booking["deposit_held_cents"]) > 0:
        raise StateError(
            f"booking {booking['code']} still holds"
            f" {booking['deposit_held_cents']} deposit cents;"
            " release or forfeit the remainder before finalising"
        )
    forfeited = int(booking["deposit_forfeited_cents"])
    released = int(booking["deposit_released_cents"])
    total = int(settlement["total_charges_cents"])
    db.execute(
        "UPDATE events_settlements SET status = 'finalised', finalised_by = ?,"
        " finalised_on = ?, deposit_held_cents = 0, deposit_forfeited_cents = ?,"
        " deposit_released_cents = ?, balance_due_cents = ? WHERE id = ?",
        (actor, day.isoformat(), forfeited, released, total - forfeited, settlement["id"]),
    )
    db.execute(
        "UPDATE events_settlement_lines SET amount_cents = ?"
        " WHERE settlement_id = ? AND kind = 'deposit_forfeit'",
        (-forfeited, settlement["id"]),
    )
    db.execute(
        "UPDATE events_settlement_lines SET amount_cents = ?"
        " WHERE settlement_id = ? AND kind = 'deposit_release'",
        (-released, settlement["id"]),
    )
    db.execute("UPDATE events_bookings SET status = 'settled' WHERE id = ?", (booking["id"],))
    audit(
        db,
        actor,
        "events_settlement.finalise",
        "events_settlement",
        int(settlement["id"]),
        {"code": code, "booking": booking["code"], "balance_due_cents": total - forfeited},
    )
    audit(
        db,
        actor,
        "events_booking.status",
        "events_booking",
        int(booking["id"]),
        {"code": booking["code"], "from": "collected", "to": "settled"},
    )
    return get_settlement(db, code)
