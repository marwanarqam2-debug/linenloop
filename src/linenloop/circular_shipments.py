"""Shipments of one sorted stream to one recycling partner.

A shipment is where every earlier promise is checked at once.
The lot must be sorted and the stream grams must still be
available -- sorted grams minus grams already promised to other
shipments -- so the same textile is never sold twice. The partner
must be active, its process must honestly take the stream, every
fibre in the lot composition must be accepted within its share
cap, the planned date must fall inside the partner's capacity
period with room under the ceiling, and the partner's
certification must cover the due date.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import (
    DISCREPANCY_NOTE_BPS,
    require_cents,
    require_date_order,
    require_grams,
    stream,
    stream_fits_process,
)
from linenloop.circular_lots import get_lot, lot_fibres
from linenloop.circular_partners import (
    COMMITTED_STATUSES,
    committed_grams,
    get_partner,
    partner_fibres,
)
from linenloop.circular_sorting import completed_run_for_lot, outcome_grams
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError
from linenloop.records import (
    create_coded,
    fetch_coded_row,
    stamp,
)

SHIPMENT_STATUSES = ("planned", "dispatched", "received", "cancelled", "rejected")
_SHIPMENT_SELECT = (
    "SELECT x.*, l.code AS lot_code, p.code AS partner_code,"
    " p.process_kind AS partner_process FROM circular_shipments x"
    " JOIN circular_lots l ON l.id = x.lot_id"
    " JOIN circular_partners p ON p.id = x.partner_id"
)


def _check_fibre_fit(db: Database, lot: Row, partner: Row) -> None:
    """Every lot fibre accepted by the partner, within its cap."""
    accepted = {
        str(row["fibre_kind"]): int(row["max_share_bps"])
        for row in partner_fibres(db, int(partner["id"]))
    }
    for row in lot_fibres(db, int(lot["id"])):
        kind = str(row["fibre_kind"])
        share = int(row["share_bps"])
        if kind not in accepted:
            raise ConflictError(
                f"partner {partner['code']} does not accept {kind},"
                f" which is {share} bps of lot {lot['code']}"
            )
        if share > accepted[kind]:
            raise ConflictError(
                f"lot {lot['code']} is {share} bps {kind}; partner"
                f" {partner['code']} accepts at most {accepted[kind]} bps"
            )


def stream_available_grams(db: Database, lot_id: int, stream_kind: str) -> int:
    """Sorted stream grams not yet promised to a live shipment."""
    run = completed_run_for_lot(db, lot_id)
    if run is None:
        return 0
    sorted_grams = outcome_grams(db, int(run["id"]))[stream_kind]
    marks = ", ".join("?" for _ in COMMITTED_STATUSES)
    row = db.query_one(
        "SELECT COALESCE(SUM(grams), 0) AS total FROM circular_shipments"  # noqa: S608
        f" WHERE lot_id = ? AND stream_kind = ? AND status IN ({marks})",
        (lot_id, stream_kind, *COMMITTED_STATUSES),
    )
    promised = int(row["total"]) if row else 0
    return sorted_grams - promised


@mutation
def add_shipment(
    db: Database,
    actor: str,
    code: str,
    lot_code: str,
    partner_code: str,
    stream_kind: str,
    grams: int,
    planned_on: str,
    due_on: str,
    transport_cost_cents: int = 0,
) -> Row:
    code = v.require_code(code, "shipment code")
    lot = get_lot(db, lot_code)
    partner = get_partner(db, partner_code)
    kind = stream(stream_kind)
    amount = require_grams(grams, "shipment grams", 1)
    planned = v.parse_date(planned_on, "planned on")
    due = v.parse_date(due_on, "due on")
    require_date_order(planned, due, "planned on", "due on")
    if lot["status"] != "sorted":
        raise StateError(f"lot {lot_code} is {lot['status']}; shipments draw on sorted lots")
    if partner["status"] != "active":
        raise StateError(f"partner {partner_code} is {partner['status']}, not active")
    if not stream_fits_process(kind, str(partner["process_kind"])):
        raise ConflictError(
            f"partner {partner_code} runs {partner['process_kind']},"
            f" which does not take the {kind} stream"
        )
    _check_fibre_fit(db, lot, partner)
    available = stream_available_grams(db, int(lot["id"]), kind)
    if amount > available:
        raise ConflictError(
            f"lot {lot_code} has {available} unpromised {kind} grams;"
            f" shipment of {amount} grams would promise textile twice"
        )
    if (
        not str(partner["capacity_start_on"])
        <= planned.isoformat()
        <= str(partner["capacity_end_on"])
    ):
        raise ConflictError(
            f"planned on {planned} falls outside partner {partner_code} capacity"
            f" period {partner['capacity_start_on']} to {partner['capacity_end_on']}"
        )
    committed = committed_grams(db, partner)
    if committed + amount > int(partner["capacity_grams"]):
        raise ConflictError(
            f"partner {partner_code} has {int(partner['capacity_grams']) - committed}"
            f" grams of capacity left; shipment of {amount} grams exceeds the ceiling"
        )
    if due.isoformat() > str(partner["certified_until_on"]):
        raise ConflictError(
            f"partner {partner_code} certification ends"
            f" {partner['certified_until_on']}, before the due date {due}"
        )
    create_coded(
        db,
        actor,
        "circular_shipments",
        "circular_shipment",
        "shipment",
        {
            "code": code,
            "lot_id": lot["id"],
            "partner_id": partner["id"],
            "stream_kind": kind,
            "grams": amount,
            "transport_cost_cents": require_cents(transport_cost_cents, "transport cost cents"),
            "planned_on": planned.isoformat(),
            "due_on": due.isoformat(),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "lot": lot_code, "partner": partner_code, "grams": amount},
    )
    return shipment_detail(db, code)


def get_shipment(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _SHIPMENT_SELECT, code, "shipment")


def custody_rows(db: Database, shipment_id: int) -> list[Row]:
    """Handovers in sequence order."""
    return db.query(
        "SELECT seq, from_party, to_party, handed_on, grams, seal_ref,"
        " recorded_by FROM circular_custody WHERE shipment_id = ? ORDER BY seq",
        (shipment_id,),
    )


def shipment_detail(db: Database, code: str) -> Row:
    """One shipment with its custody chain and discrepancy rate."""
    shipment = get_shipment(db, code)
    shipment["custody"] = custody_rows(db, int(shipment["id"]))
    shipment["discrepancy_bps"] = ratio_bps(
        int(shipment["discrepancy_grams"]), int(shipment["grams"])
    )
    shipment["discrepancy_flagged"] = (
        shipment["status"] == "received" and int(shipment["discrepancy_bps"]) > DISCREPANCY_NOTE_BPS
    )
    return shipment
