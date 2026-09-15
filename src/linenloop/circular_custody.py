"""Chain-of-custody handovers for circular shipments.

Every holder of a load is a row: who handed it over, who took it,
on what date, how many grams, under which seal. The chain is a
sequence with no gaps and no teleports -- the first handover
starts at the lot's origin, each later handover starts where the
previous one ended, dates never run backwards, and grams never
grow along the way. A handover to oneself is not a handover.

Custody is recorded while a shipment is planned or dispatched;
once received, cancelled or rejected the chain is history and
history is not edited. Receipt in the shipments module demands
the chain end at the partner, so the last handover is the proof
the load actually arrived where the diversion figures claim.
Seal references are required text: an unsealed load whose grams
shrink in transit has no story worth believing. The summary view
names the current holder and the gram loss along the chain, so a
load that left at 400 kilograms and rests at 392 has its loss
attached to the leg where it happened, not discovered at receipt
as an unexplained discrepancy against the partner.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.circular_common import CHILD_TABLES, party_code, require_grams
from linenloop.circular_shipments import custody_rows, get_shipment
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import audit_row, insert_child, row_by_id, stamp


@mutation
def add_handover(
    db: Database,
    actor: str,
    shipment_code: str,
    from_party: str,
    to_party: str,
    handed_on: str,
    grams: int,
    seal_ref: str,
) -> Row:
    """Append the next handover to a shipment's custody chain."""
    shipment = get_shipment(db, shipment_code)
    if shipment["status"] not in ("planned", "dispatched"):
        raise StateError(
            f"shipment {shipment_code} is {shipment['status']};"
            " custody is recorded only while planned or dispatched"
        )
    giver = party_code(from_party, "from party")
    taker = party_code(to_party, "to party")
    if giver == taker:
        raise ValidationError(f"handover for {shipment_code} names {giver} on both sides")
    day = v.parse_date(handed_on, "handed on")
    amount = require_grams(grams, "handover grams", 1)
    if amount > int(shipment["grams"]):
        raise ValidationError(f"handover grams {amount} exceed shipment grams {shipment['grams']}")
    chain = custody_rows(db, int(shipment["id"]))
    if not chain:
        origin = db.query_one(
            "SELECT origin_code FROM circular_lots WHERE id = ?", (shipment["lot_id"],)
        )
        expected = str(origin["origin_code"]) if origin else ""
        if giver != expected:
            raise ValidationError(
                f"first handover for {shipment_code} must start at the lot"
                f" origin {expected}, not {giver}"
            )
        if day.isoformat() < str(shipment["planned_on"]):
            raise ValidationError(
                f"handed on must not be before planned on ({shipment['planned_on']})"
            )
    else:
        last = chain[-1]
        if giver != str(last["to_party"]):
            raise ValidationError(
                f"handover for {shipment_code} must start at {last['to_party']},"
                f" where the chain currently rests, not {giver}"
            )
        if day.isoformat() < str(last["handed_on"]):
            raise ValidationError(
                f"handed on must not be before the previous handover ({last['handed_on']})"
            )
        if amount > int(last["grams"]):
            raise ValidationError(
                f"handover grams {amount} exceed the {last['grams']} grams"
                " the previous holder took; mass does not grow in custody"
            )
    seq = len(chain) + 1
    row_id = insert_child(
        db,
        "circular_custody",
        {
            "shipment_id": shipment["id"],
            "seq": seq,
            "from_party": giver,
            "to_party": taker,
            "handed_on": day.isoformat(),
            "grams": amount,
            "seal_ref": v.require_text(seal_ref, "seal reference"),
            "recorded_by": actor,
            "created_at": stamp(),
        },
        CHILD_TABLES,
    )
    audit_row(
        db,
        actor,
        "circular_shipment.custody",
        "circular_shipment",
        int(shipment["id"]),
        {"code": shipment_code, "seq": seq, "from_party": giver, "to_party": taker},
    )
    row = row_by_id(db, "circular_custody", row_id)
    row["shipment_code"] = shipment_code
    return row


def list_handovers(db: Database, shipment_code: str) -> list[Row]:
    """The full chain for one shipment, in sequence order."""
    shipment = get_shipment(db, shipment_code)
    rows = custody_rows(db, int(shipment["id"]))
    for row in rows:
        row["shipment_code"] = shipment_code
    return rows


def custody_summary(db: Database, shipment_code: str) -> Row:
    """Chain length, current holder and gram loss along the way."""
    shipment = get_shipment(db, shipment_code)
    chain = custody_rows(db, int(shipment["id"]))
    first_grams = int(chain[0]["grams"]) if chain else 0
    last_grams = int(chain[-1]["grams"]) if chain else 0
    return {
        "shipment_code": shipment_code,
        "handovers": len(chain),
        "current_holder": str(chain[-1]["to_party"]) if chain else "",
        "first_grams": first_grams,
        "last_grams": last_grams,
        "custody_loss_grams": first_grams - last_grams,
        "ends_at_partner": bool(chain)
        and str(chain[-1]["to_party"]) == str(shipment["partner_code"]),
    }
