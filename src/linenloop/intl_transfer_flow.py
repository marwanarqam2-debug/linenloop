"""Transfer flow: declaration pricing and the customs state machine.

Declaring prices every line against the tariff in force on the ship
date and snapshots the rate behind each duty figure; a line with no
rate in force refuses the whole declaration rather than travelling
duty-free by omission. After declaration the lines are frozen.
Dispatch needs a live filed customs declaration; clearance needs it
accepted or released. Every move is an event row as well as an
audit entry.
"""

from __future__ import annotations

from datetime import date

from linenloop import validation as v
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.intl_common import audit, duty_cents, insert_line, stamp
from linenloop.intl_tariffs import rate_in_force
from linenloop.intl_transfers import (
    STATUSES,
    TRANSITIONS,
    get_transfer,
    refresh_totals,
)
from linenloop.records import check_transition


def _event(db: Database, actor: str, transfer: Row, target: str, on: date, note: str) -> None:
    insert_line(
        db,
        "intl_transfer_events",
        {
            "transfer_id": int(transfer["id"]),
            "from_status": str(transfer["status"]),
            "to_status": target,
            "actor": actor,
            "on_date": on.isoformat(),
            "note": note,
            "created_at": stamp(),
        },
    )
    audit(
        db,
        actor,
        "intl_transfer.status",
        "intl_transfer",
        int(transfer["id"]),
        {"code": transfer["code"], "from": transfer["status"], "to": target},
    )


@mutation
def declare_transfer(db: Database, actor: str, code: str, on: str) -> Row:
    """Price every line at the ship-date tariff and freeze the transfer."""
    transfer = get_transfer(db, code)
    check_transition(str(transfer["status"]), "declared", TRANSITIONS, "transfer", code)
    declared_on = v.parse_date(on, "declaration date")
    if declared_on > date.fromisoformat(str(transfer["ship_on"])):
        raise StateError(
            f"transfer {code} ships {transfer['ship_on']}; it cannot be declared after shipping"
        )
    lines = transfer["lines"]
    if not lines:
        raise StateError(f"transfer {code} has no lines to declare")
    ship = date.fromisoformat(str(transfer["ship_on"]))
    for line in lines:
        rate = rate_in_force(
            db,
            int(transfer["origin_country_id"]),
            int(transfer["dest_country_id"]),
            int(line["commodity_id"]),
            ship,
        )
        if rate is None:
            raise ConflictError(
                f"no tariff in force on {ship} for"
                f" {transfer['origin_country_code']}->{transfer['dest_country_code']}"
                f" commodity {line['commodity_code']}; price the lane before declaring"
            )
        duty = duty_cents(
            int(line["declared_cents"]),
            int(line["quantity"]),
            int(rate["rate_bps"]),
            int(rate["specific_cents_per_unit"]),
            int(rate["minimum_duty_cents"]),
        )
        db.execute(
            "UPDATE intl_transfer_lines SET tariff_rate_id = ?, rate_bps = ?,"
            " specific_cents_per_unit = ?, minimum_duty_cents = ?, duty_cents = ?"
            " WHERE id = ?",
            (
                rate["id"],
                rate["rate_bps"],
                rate["specific_cents_per_unit"],
                rate["minimum_duty_cents"],
                duty,
                line["id"],
            ),
        )
    refresh_totals(db, int(transfer["id"]))
    db.execute(
        "UPDATE intl_transfers SET status = 'declared', declared_by = ?,"
        " declared_on = ? WHERE id = ?",
        (actor, declared_on.isoformat(), transfer["id"]),
    )
    _event(db, actor, transfer, "declared", declared_on, "")
    return get_transfer(db, code)


def _live_declaration(db: Database, transfer_id: int) -> Row | None:
    return db.query_one(
        "SELECT * FROM intl_customs_declarations WHERE transfer_id = ?"
        " AND status <> 'rejected' ORDER BY id DESC LIMIT 1",
        (transfer_id,),
    )


@mutation
def advance_transfer(
    db: Database, actor: str, code: str, target: str, on: str, note: str = ""
) -> Row:
    """Move a transfer along its state machine, with customs gates."""
    transfer = get_transfer(db, code)
    cleaned = v.require_choice(target, STATUSES, "target status")
    if cleaned == "declared":
        raise StateError("use declare to price and declare a transfer")
    check_transition(str(transfer["status"]), cleaned, TRANSITIONS, "transfer", code)
    when = v.parse_date(on, "event date")
    ship = date.fromisoformat(str(transfer["ship_on"]))
    if cleaned in ("in_transit", "customs_hold", "cleared", "received") and when < ship:
        raise StateError(f"transfer {code} cannot be {cleaned} on {when} before shipping {ship}")
    if cleaned == "in_transit":
        declaration = _live_declaration(db, int(transfer["id"]))
        if declaration is None or declaration["status"] not in (
            "filed",
            "accepted",
            "released",
        ):
            raise StateError(f"transfer {code} cannot dispatch without a filed customs declaration")
    if cleaned == "cleared":
        declaration = _live_declaration(db, int(transfer["id"]))
        if declaration is None or declaration["status"] not in ("accepted", "released"):
            raise StateError(
                f"transfer {code} cannot clear customs until its declaration"
                " is accepted or released"
            )
    if cleaned == "cancelled" and not note.strip():
        raise ValidationError("cancelling a transfer needs a reason in the note")
    db.execute(
        "UPDATE intl_transfers SET status = ?,"
        " received_on = CASE WHEN ? = 'received' THEN ? ELSE received_on END,"
        " cancel_reason = CASE WHEN ? = 'cancelled' THEN ? ELSE cancel_reason END"
        " WHERE id = ?",
        (cleaned, cleaned, when.isoformat(), cleaned, note.strip(), transfer["id"]),
    )
    _event(db, actor, transfer, cleaned, when, v.optional_text(note, "note"))
    return get_transfer(db, code)
