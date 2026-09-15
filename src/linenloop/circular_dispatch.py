"""Dispatch, receipt and abandonment of circular shipments.

Dispatch demands a first custody handover and a vehicle
reference, inside the planned-to-due window: replan a late load
instead of dispatching it late and calling the plan honest.
Receipt is a second-person act against the dispatcher, demands
the custody chain end at the partner, and records the grams that
actually arrived with the discrepancy named -- a short load
beyond the note threshold needs a written explanation, not a
shrug, and received grams may never exceed shipped grams because
textile does not gain mass in transit. Abandoning a planned
shipment cancels it; abandoning a dispatched one records a
partner rejection. Both release stream grams and capacity,
because textile that never landed was never recycled.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import DISCREPANCY_NOTE_BPS, require_grams
from linenloop.circular_shipments import custody_rows, get_shipment, shipment_detail
from linenloop.db import Database, Row, mutation
from linenloop.errors import StateError, ValidationError
from linenloop.records import audit_row, require_second_person


@mutation
def dispatch_shipment(db: Database, actor: str, code: str, on: str, vehicle_ref: str) -> Row:
    """Dispatch a planned shipment that custody has handed over."""
    shipment = get_shipment(db, code)
    if shipment["status"] != "planned":
        raise StateError(f"shipment {code} is {shipment['status']}, not planned")
    day = v.parse_date(on, "dispatched on")
    if day.isoformat() < str(shipment["planned_on"]):
        raise ValidationError(
            f"dispatched on must not be before planned on ({shipment['planned_on']})"
        )
    if day.isoformat() > str(shipment["due_on"]):
        raise ValidationError(
            f"dispatched on must not be after due on ({shipment['due_on']});"
            " replan the shipment instead of dispatching late"
        )
    chain = custody_rows(db, int(shipment["id"]))
    if not chain:
        raise StateError(
            f"shipment {code} has no custody handover;"
            " record who took the load before dispatching it"
        )
    if str(chain[-1]["handed_on"]) > day.isoformat():
        raise ValidationError("dispatched on must not be before the last custody handover")
    db.execute(
        "UPDATE circular_shipments SET status = 'dispatched',"
        " dispatched_by = ?, dispatched_on = ?, vehicle_ref = ? WHERE id = ?",
        (
            actor,
            day.isoformat(),
            v.require_text(vehicle_ref, "vehicle reference"),
            shipment["id"],
        ),
    )
    audit_row(
        db,
        actor,
        "circular_shipment.dispatch",
        "circular_shipment",
        int(shipment["id"]),
        {"code": code, "dispatched_on": day.isoformat()},
    )
    return shipment_detail(db, code)


@mutation
def receive_shipment(
    db: Database,
    actor: str,
    code: str,
    on: str,
    received_grams: int,
    discrepancy_note: str = "",
) -> Row:
    """Record partner receipt, second person, grams actually landed.

    The custody chain must end at the partner, received grams may
    not exceed shipped grams, and a shortfall beyond the note
    threshold needs a written explanation on the record.
    """
    shipment = get_shipment(db, code)
    if shipment["status"] != "dispatched":
        raise StateError(f"shipment {code} is {shipment['status']}, not dispatched")
    require_second_person(actor, str(shipment["dispatched_by"]), f"receiving shipment {code}")
    day = v.parse_date(on, "received on")
    if day.isoformat() < str(shipment["dispatched_on"]):
        raise ValidationError(
            f"received on must not be before dispatched on ({shipment['dispatched_on']})"
        )
    amount = require_grams(received_grams, "received grams", 1)
    if amount > int(shipment["grams"]):
        raise ValidationError(
            f"received grams {amount} exceed shipped grams {shipment['grams']};"
            " textile does not gain mass in transit"
        )
    chain = custody_rows(db, int(shipment["id"]))
    if not chain or str(chain[-1]["to_party"]) != str(shipment["partner_code"]):
        raise StateError(
            f"shipment {code} custody does not end at partner"
            f" {shipment['partner_code']}; record the final handover first"
        )
    if day.isoformat() < str(chain[-1]["handed_on"]):
        raise ValidationError("received on must not be before the final custody handover")
    discrepancy = int(shipment["grams"]) - amount
    note = v.optional_text(discrepancy_note, "discrepancy note", 500)
    if ratio_bps(discrepancy, int(shipment["grams"])) > DISCREPANCY_NOTE_BPS and not note:
        raise ValidationError(
            f"shipment {code} is short {discrepancy} grams;"
            " a discrepancy note is required beyond the threshold"
        )
    db.execute(
        "UPDATE circular_shipments SET status = 'received', received_by = ?,"
        " received_on = ?, received_grams = ?, discrepancy_grams = ?,"
        " discrepancy_note = ? WHERE id = ?",
        (actor, day.isoformat(), amount, discrepancy, note, shipment["id"]),
    )
    audit_row(
        db,
        actor,
        "circular_shipment.receive",
        "circular_shipment",
        int(shipment["id"]),
        {"code": code, "received_grams": amount, "discrepancy_grams": discrepancy},
    )
    return shipment_detail(db, code)


@mutation
def abandon_shipment(db: Database, actor: str, code: str, reason: str) -> Row:
    """Cancel a planned shipment or record a dispatched rejection."""
    shipment = get_shipment(db, code)
    if shipment["status"] not in ("planned", "dispatched"):
        raise StateError(
            f"shipment {code} is {shipment['status']}; only planned or"
            " dispatched shipments can be abandoned"
        )
    target = "cancelled" if shipment["status"] == "planned" else "rejected"
    db.execute(
        "UPDATE circular_shipments SET status = ?, abandon_reason = ? WHERE id = ?",
        (target, v.require_text(reason, "abandon reason", 500), shipment["id"]),
    )
    audit_row(
        db,
        actor,
        f"circular_shipment.{target}",
        "circular_shipment",
        int(shipment["id"]),
        {"code": code, "reason": reason},
    )
    return shipment_detail(db, code)
