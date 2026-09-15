"""Seed shapes for the circular round: lot to claim, duty to settlement.

Four active partners (mechanical recycler REC-1 capped at 500 bps
elastane, reuse sorter, downcycler, disposal site) and one
1,000,000-gram end-of-contract lot, 6000 bps cotton, 3500 bps
polyester, 500 bps elastane, sealed by jo. Sorting splits it
200,000 reuse / 550,000 recycle / 150,000 downcycle / 100,000
landfill, a 9000-bps diversion rate. Every stream ships and lands
(the recycle load 2,000 grams short at 548,000), fibre-to-fibre
output nets 400,000 grams at 8000 bps yield, a 300,000-gram claim
publishes against it, and a GB bed-linen EPR obligation places
1,000,000 grams at 85 cents per kilogram with a 1000-bps eco
discount: a 76,500-cent fee, accrued by sam, settled by jo.
"""

from __future__ import annotations

from conftest import ACTOR
from linenloop import (
    circular_claims,
    circular_custody,
    circular_dispatch,
    circular_epr,
    circular_lots,
    circular_outputs,
    circular_partners,
    circular_shipments,
    circular_sorting,
)
from linenloop.db import Database

SECOND = "jo"
LOT_GRAMS = 1_000_000
RECYCLE_GRAMS = 550_000
RECEIVED_RECYCLE_GRAMS = 548_000
NET_OUTPUT_GRAMS = 400_000
EPR_FEE_CENTS = 76_500


def _partner(db: Database, code: str, name: str, process_kind: str, capacity_grams: int) -> None:
    circular_partners.add_partner(
        db,
        ACTOR,
        code,
        name,
        process_kind,
        "GB",
        capacity_grams,
        "2027-01-01",
        "2027-12-31",
        f"CERT-{code}",
        "2028-06-30",
    )
    circular_partners.add_partner_fibre(db, ACTOR, code, "cotton")
    circular_partners.add_partner_fibre(db, ACTOR, code, "polyester")
    cap = 500 if code == "REC-1" else 10000
    circular_partners.add_partner_fibre(db, ACTOR, code, "elastane", cap)
    circular_partners.set_partner_status(db, ACTOR, code, "active", on="2027-01-05")


def partners(db: Database) -> None:
    _partner(db, "REC-1", "ReFibre Mechanical", "mechanical_recycling", 2_000_000)
    _partner(db, "REUSE-1", "Second Service Sorters", "reuse", 500_000)
    _partner(db, "DOWN-1", "Wipe and Fill", "downcycling", 500_000)
    _partner(db, "DISP-1", "Final Rest Disposal", "disposal", 500_000)


def lot(db: Database, code: str = "LOT-1") -> None:
    circular_lots.add_lot(
        db, ACTOR, code, "end_of_contract", "PLANT-1", "2027-02-01", LOT_GRAMS, 4000
    )
    circular_lots.add_lot_fibre(db, ACTOR, code, "cotton", 6000)
    circular_lots.add_lot_fibre(db, ACTOR, code, "polyester", 3500)
    circular_lots.add_lot_fibre(db, ACTOR, code, "elastane", 500)


def sealed_lot(db: Database) -> None:
    lot(db)
    circular_lots.seal_lot(db, SECOND, "LOT-1", "2027-02-03")


def sorted_lot(db: Database) -> None:
    partners(db)
    sealed_lot(db)
    circular_sorting.add_sorting_run(db, ACTOR, "SORT-1", "LOT-1", "2027-02-05", "SORT-TEAM")
    for outcome_kind, grams in (
        ("reuse", 200_000),
        ("recycle", RECYCLE_GRAMS),
        ("downcycle", 150_000),
        ("landfill", 100_000),
    ):
        circular_sorting.add_outcome(db, ACTOR, "SORT-1", outcome_kind, grams)
    circular_sorting.complete_sorting(db, ACTOR, "SORT-1", "2027-02-06")


def _ship(
    db: Database,
    code: str,
    partner_code: str,
    stream_kind: str,
    grams: int,
    received_grams: int,
    due_on: str,
    received_on: str,
) -> None:
    circular_shipments.add_shipment(
        db,
        ACTOR,
        code,
        "LOT-1",
        partner_code,
        stream_kind,
        grams,
        "2027-02-10",
        due_on,
        transport_cost_cents=12_500 if code == "SHP-REC" else 5_000,
    )
    circular_custody.add_handover(
        db, ACTOR, code, "PLANT-1", "CARRIER-1", "2027-02-10", grams, f"SEAL-{code}-1"
    )
    circular_dispatch.dispatch_shipment(db, ACTOR, code, "2027-02-10", "VEH-1")
    circular_custody.add_handover(
        db,
        ACTOR,
        code,
        "CARRIER-1",
        partner_code,
        received_on,
        received_grams,
        f"SEAL-{code}-2",
    )
    circular_dispatch.receive_shipment(db, SECOND, code, received_on, received_grams)


def shipped(db: Database) -> None:
    """All four streams landed; the recycle load 2,000 grams short."""
    sorted_lot(db)
    _ship(
        db,
        "SHP-REC",
        "REC-1",
        "recycle",
        RECYCLE_GRAMS,
        RECEIVED_RECYCLE_GRAMS,
        "2027-02-20",
        "2027-02-12",
    )
    _ship(db, "SHP-REUSE", "REUSE-1", "reuse", 200_000, 200_000, "2027-02-15", "2027-02-11")
    _ship(db, "SHP-DOWN", "DOWN-1", "downcycle", 150_000, 150_000, "2027-02-15", "2027-02-11")
    _ship(db, "SHP-LAND", "DISP-1", "landfill", 100_000, 100_000, "2027-02-15", "2027-02-11")


def verified_output(db: Database) -> None:
    shipped(db)
    circular_outputs.add_output_batch(
        db,
        ACTOR,
        "OUT-1",
        "SHP-REC",
        "cotton",
        "2027-03-01",
        500_000,
        420_000,
        20_000,
        "EV-OUT-1",
    )
    circular_outputs.decide_output_batch(db, SECOND, "OUT-1", "verified", "2027-03-05")


def published_claim(db: Database) -> None:
    verified_output(db)
    circular_claims.add_claim(
        db,
        ACTOR,
        "CLM-1",
        "OUT-1",
        "recycled_content",
        "SHEET-RANGE",
        "2027-04-01",
        "2027-06-30",
        800_000,
        300_000,
        "EV-CLM-1",
    )
    circular_claims.decide_claim(db, SECOND, "CLM-1", "verified", "2027-04-02")
    circular_claims.publish_claim(db, ACTOR, "CLM-1", "2027-04-03")


def settled_epr(db: Database) -> None:
    circular_epr.add_obligation(
        db,
        ACTOR,
        "EPR-GB-1",
        "GB",
        "bed_linen",
        "2027-01-01",
        "2027-03-31",
        85,
        recycled_share_bps=6000,
    )
    circular_epr.add_placement(db, ACTOR, "EPR-GB-1", "2027-01-15", 400_000, "REF-1")
    circular_epr.add_placement(db, ACTOR, "EPR-GB-1", "2027-02-15", 600_000, "REF-2")
    circular_epr.accrue_obligation(db, ACTOR, "EPR-GB-1", "2027-04-05")
    circular_epr.settle_obligation(db, SECOND, "EPR-GB-1", "2027-04-10", EPR_FEE_CENTS, "PAY-1")


def circular_world(db: Database) -> None:
    published_claim(db)
    settled_epr(db)
    circular_lots.close_lot(db, ACTOR, "LOT-1", "2027-04-15")
