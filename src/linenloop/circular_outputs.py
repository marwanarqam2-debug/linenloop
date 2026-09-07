"""Fibre-to-fibre output batches: recycled yield, honestly net.

An output batch is what a recycler actually produced from one
received recycle-stream shipment: input grams drawn against the
grams that landed, gross output grams, and the contamination
deducted before anyone may call the rest recycled fibre. Net
output is gross minus contamination and the yield in basis points
is net over input, both stamped at creation from exact integer
grams. Gross may never exceed input -- a recycler does not create
mass -- and cumulative input across live batches may never exceed
the received grams, so one load cannot be recycled twice on
paper.

The output fibre must be one the lot actually contained and the
partner actually accepts: claiming virgin-equivalent cotton out
of a polyester lot is exactly the fraud this round exists to
prevent. Verification is a second-person act against the person
who recorded the batch, with an evidence reference required at
creation; rejection needs a reason and releases the input grams
back to the shipment. Only verified batches can carry recycled-
content claims.
"""

from __future__ import annotations

from linenloop import validation as v
from linenloop.arithmetic import ratio_bps
from linenloop.circular_common import fibre, require_grams
from linenloop.circular_lots import lot_fibres
from linenloop.circular_partners import partner_fibres
from linenloop.circular_shipments import get_shipment
from linenloop.db import Database, Row, mutation
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.records import (
    audit_row,
    create_coded,
    fetch_coded_row,
    require_second_person,
    stamp,
)

OUTPUT_STATUSES = ("draft", "verified", "rejected")
_OUTPUT_SELECT = (
    "SELECT x.*, s.code AS shipment_code, s.partner_id AS partner_id,"
    " l.code AS lot_code FROM circular_output_batches x"
    " JOIN circular_shipments s ON s.id = x.shipment_id"
    " JOIN circular_lots l ON l.id = s.lot_id"
)
# Batches in these states hold input grams against the shipment.
LIVE_STATUSES = ("draft", "verified")


def input_committed_grams(db: Database, shipment_id: int) -> int:
    """Input grams already drawn by live batches on a shipment."""
    marks = ", ".join("?" for _ in LIVE_STATUSES)
    row = db.query_one(
        "SELECT COALESCE(SUM(input_grams), 0) AS total"  # noqa: S608
        f" FROM circular_output_batches WHERE shipment_id = ? AND status IN ({marks})",
        (shipment_id, *LIVE_STATUSES),
    )
    return int(row["total"]) if row else 0


@mutation
def add_output_batch(
    db: Database,
    actor: str,
    code: str,
    shipment_code: str,
    fibre_kind: str,
    produced_on: str,
    input_grams: int,
    gross_grams: int,
    contamination_grams: int,
    evidence_ref: str,
) -> Row:
    code = v.require_code(code, "output batch code")
    shipment = get_shipment(db, shipment_code)
    if shipment["status"] != "received":
        raise StateError(
            f"shipment {shipment_code} is {shipment['status']};"
            " output batches draw on received shipments"
        )
    if shipment["stream_kind"] != "recycle":
        raise StateError(
            f"shipment {shipment_code} carried the {shipment['stream_kind']} stream;"
            " fibre-to-fibre output comes only from the recycle stream"
        )
    kind = fibre(fibre_kind)
    lot_kinds = {str(row["fibre_kind"]) for row in lot_fibres(db, int(shipment["lot_id"]))}
    if kind not in lot_kinds:
        raise ConflictError(
            f"lot {shipment['lot_code']} contains no {kind};"
            " output fibre must come from the lot composition"
        )
    accepted = {str(row["fibre_kind"]) for row in partner_fibres(db, int(shipment["partner_id"]))}
    if kind not in accepted:
        raise ConflictError(
            f"partner {shipment['partner_code']} does not accept {kind};"
            " it cannot report fibre-to-fibre output in it"
        )
    day = v.parse_date(produced_on, "produced on")
    if day.isoformat() < str(shipment["received_on"]):
        raise ValidationError(
            f"produced on must not be before received on ({shipment['received_on']})"
        )
    input_amount = require_grams(input_grams, "input grams", 1)
    gross = require_grams(gross_grams, "gross grams", 1)
    contamination = require_grams(contamination_grams, "contamination grams")
    if gross > input_amount:
        raise ValidationError(
            f"gross grams {gross} exceed input grams {input_amount}; recycling does not create mass"
        )
    if contamination >= gross:
        raise ValidationError(
            f"contamination grams {contamination} must be below gross grams {gross};"
            " a batch with no net fibre is a disposal record, not output"
        )
    committed = input_committed_grams(db, int(shipment["id"]))
    if committed + input_amount > int(shipment["received_grams"]):
        raise ConflictError(
            f"shipment {shipment_code} landed {shipment['received_grams']} grams"
            f" with {committed} already drawn as input;"
            f" batch input of {input_amount} grams exceeds what arrived"
        )
    net = gross - contamination
    create_coded(
        db,
        actor,
        "circular_output_batches",
        "circular_output_batch",
        "output batch",
        {
            "code": code,
            "shipment_id": shipment["id"],
            "fibre_kind": kind,
            "produced_on": day.isoformat(),
            "input_grams": input_amount,
            "gross_grams": gross,
            "contamination_grams": contamination,
            "net_grams": net,
            "yield_bps": ratio_bps(net, input_amount),
            "evidence_ref": v.require_text(evidence_ref, "evidence reference"),
            "created_by": actor,
            "created_at": stamp(),
        },
        {"code": code, "shipment": shipment_code, "net_grams": net},
    )
    return output_detail(db, code)


def get_output_batch(db: Database, code: str) -> Row:
    return fetch_coded_row(db, _OUTPUT_SELECT, code, "output batch")


def claimed_grams(db: Database, batch_id: int) -> int:
    """Grams already verified or published as claims on a batch."""
    row = db.query_one(
        "SELECT COALESCE(SUM(claimed_grams), 0) AS total FROM circular_claims"
        " WHERE output_batch_id = ? AND status IN ('verified', 'published')",
        (batch_id,),
    )
    return int(row["total"]) if row else 0


def output_detail(db: Database, code: str) -> Row:
    """One batch with claim drawdown against its net output."""
    batch = get_output_batch(db, code)
    claimed = claimed_grams(db, int(batch["id"]))
    batch["claimed_grams"] = claimed
    batch["unclaimed_grams"] = int(batch["net_grams"]) - claimed
    batch["contamination_bps"] = ratio_bps(
        int(batch["contamination_grams"]), int(batch["gross_grams"])
    )
    return batch


@mutation
def decide_output_batch(
    db: Database,
    actor: str,
    code: str,
    decision: str,
    on: str,
    reason: str = "",
) -> Row:
    """Verify or reject a draft batch, second person either way."""
    batch = get_output_batch(db, code)
    if batch["status"] != "draft":
        raise StateError(f"output batch {code} is {batch['status']}, not draft")
    target = v.require_choice(decision, ("verified", "rejected"), "decision")
    require_second_person(actor, str(batch["created_by"]), f"deciding output batch {code}")
    day = v.parse_date(on, "decided on")
    if day.isoformat() < str(batch["produced_on"]):
        raise ValidationError(f"decided on must not be before produced on ({batch['produced_on']})")
    if target == "rejected" and not reason.strip():
        raise ValidationError(f"rejecting output batch {code} needs a reason")
    db.execute(
        "UPDATE circular_output_batches SET status = ?, verified_by = ?,"
        " verified_on = ?, rejection_reason = ? WHERE id = ?",
        (
            target,
            actor,
            day.isoformat(),
            v.optional_text(reason, "rejection reason", 500),
            batch["id"],
        ),
    )
    audit_row(
        db,
        actor,
        f"circular_output_batch.{target}",
        "circular_output_batch",
        int(batch["id"]),
        {
            "code": code,
            "net_grams": batch["net_grams"],
            "yield_bps": batch["yield_bps"],
        },
    )
    detail = output_detail(db, code)
    detail["rejected"] = target == "rejected"
    return detail
