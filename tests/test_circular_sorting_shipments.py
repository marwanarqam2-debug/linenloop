"""Circular sorting, shipments, custody and receipt reconciliation."""

from __future__ import annotations

import pytest

from circular_seed import SECOND, partners, sealed_lot, shipped, sorted_lot
from conftest import ACTOR
from linenloop import (
    circular_custody,
    circular_dispatch,
    circular_lots,
    circular_partners,
    circular_shipments,
    circular_sorting,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_sorting_reconciles_and_stamps_diversion(db: Database) -> None:
    sorted_lot(db)
    detail = circular_sorting.sorting_detail(db, "SORT-1")
    assert detail["status"] == "completed"
    assert detail["outcome_grams"] == 1_000_000
    assert detail["landfill_grams"] == 100_000
    assert detail["diversion_bps"] == 9000
    assert detail["remaining_grams"] == 0
    assert circular_lots.get_lot(db, "LOT-1")["status"] == "sorted"


def test_sorting_completion_refuses_short_mass(db: Database) -> None:
    partners(db)
    sealed_lot(db)
    circular_sorting.add_sorting_run(db, ACTOR, "SORT-9", "LOT-1", "2027-02-05", "SORT-TEAM")
    circular_sorting.add_outcome(db, ACTOR, "SORT-9", "recycle", 900_000)
    with pytest.raises(ValidationError, match="reconcile to the gram"):
        circular_sorting.complete_sorting(db, ACTOR, "SORT-9", "2027-02-06")
    with pytest.raises(ValidationError, match="mass is conserved"):
        circular_sorting.add_outcome(db, ACTOR, "SORT-9", "reuse", 100_001)
    with pytest.raises(ConflictError, match="already records recycle"):
        circular_sorting.add_outcome(db, ACTOR, "SORT-9", "recycle", 1)


def test_sorting_cancel_returns_lot_to_sealed(db: Database) -> None:
    partners(db)
    sealed_lot(db)
    circular_sorting.add_sorting_run(db, ACTOR, "SORT-9", "LOT-1", "2027-02-05", "SORT-TEAM")
    with pytest.raises(ConflictError, match="already has live sorting run"):
        circular_sorting.add_sorting_run(db, ACTOR, "SORT-10", "LOT-1", "2027-02-05", "SORT-TEAM")
    circular_sorting.cancel_sorting(db, ACTOR, "SORT-9", "grader unavailable")
    assert circular_lots.get_lot(db, "LOT-1")["status"] == "sealed"
    circular_sorting.add_sorting_run(db, ACTOR, "SORT-10", "LOT-1", "2027-02-06", "SORT-TEAM")
    assert circular_lots.get_lot(db, "LOT-1")["status"] == "sorting"


def test_shipment_checks_process_fibre_cap_and_stream(db: Database) -> None:
    sorted_lot(db)
    with pytest.raises(ConflictError, match="does not take the landfill stream"):
        circular_shipments.add_shipment(
            db,
            ACTOR,
            "SHP-X",
            "LOT-1",
            "REC-1",
            "landfill",
            1000,
            "2027-02-10",
            "2027-02-20",
        )
    with pytest.raises(ConflictError, match="unpromised recycle grams"):
        circular_shipments.add_shipment(
            db,
            ACTOR,
            "SHP-X",
            "LOT-1",
            "REC-1",
            "recycle",
            550_001,
            "2027-02-10",
            "2027-02-20",
        )
    # A partner accepting cotton only cannot take this mixed lot.
    circular_partners.add_partner(
        db,
        ACTOR,
        "REC-2",
        "Cotton Only",
        "mechanical_recycling",
        "GB",
        2_000_000,
        "2027-01-01",
        "2027-12-31",
        "CERT-2",
        "2028-06-30",
    )
    circular_partners.add_partner_fibre(db, ACTOR, "REC-2", "cotton")
    circular_partners.set_partner_status(db, ACTOR, "REC-2", "active", on="2027-01-05")
    with pytest.raises(ConflictError, match="does not accept elastane"):
        circular_shipments.add_shipment(
            db,
            ACTOR,
            "SHP-X",
            "LOT-1",
            "REC-2",
            "recycle",
            1000,
            "2027-02-10",
            "2027-02-20",
        )


def test_shipment_capacity_ceiling_and_window(db: Database) -> None:
    sorted_lot(db)
    with pytest.raises(ConflictError, match="outside partner REC-1 capacity period"):
        circular_shipments.add_shipment(
            db,
            ACTOR,
            "SHP-X",
            "LOT-1",
            "REC-1",
            "recycle",
            1000,
            "2028-01-10",
            "2028-01-20",
        )
    circular_shipments.add_shipment(
        db,
        ACTOR,
        "SHP-A",
        "LOT-1",
        "REUSE-1",
        "reuse",
        200_000,
        "2027-02-10",
        "2027-02-15",
    )
    detail = circular_partners.partner_detail(db, "REUSE-1")
    assert detail["committed_grams"] == 200_000
    assert detail["utilisation_bps"] == 4000
    # Suspending blocks new promises but keeps the committed load.
    circular_partners.set_partner_status(db, ACTOR, "REUSE-1", "suspended")
    with pytest.raises(StateError, match="not active"):
        circular_shipments.add_shipment(
            db,
            ACTOR,
            "SHP-B",
            "LOT-1",
            "REUSE-1",
            "reuse",
            1,
            "2027-02-10",
            "2027-02-15",
        )


def test_custody_chain_sequence_rules(db: Database) -> None:
    sorted_lot(db)
    circular_shipments.add_shipment(
        db,
        ACTOR,
        "SHP-A",
        "LOT-1",
        "REC-1",
        "recycle",
        550_000,
        "2027-02-10",
        "2027-02-20",
    )
    with pytest.raises(ValidationError, match="must start at the lot origin"):
        circular_custody.add_handover(
            db, ACTOR, "SHP-A", "CARRIER-1", "REC-1", "2027-02-10", 550_000, "SEAL-1"
        )
    circular_custody.add_handover(
        db, ACTOR, "SHP-A", "PLANT-1", "CARRIER-1", "2027-02-10", 540_000, "SEAL-1"
    )
    with pytest.raises(ValidationError, match="where the chain currently rests"):
        circular_custody.add_handover(
            db, ACTOR, "SHP-A", "PLANT-1", "REC-1", "2027-02-11", 550_000, "SEAL-2"
        )
    with pytest.raises(ValidationError, match="mass does not grow"):
        circular_custody.add_handover(
            db, ACTOR, "SHP-A", "CARRIER-1", "REC-1", "2027-02-11", 545_000, "SEAL-2"
        )
    summary = circular_custody.custody_summary(db, "SHP-A")
    assert summary["handovers"] == 1
    assert summary["current_holder"] == "CARRIER-1"
    assert summary["ends_at_partner"] is False


def test_dispatch_and_receipt_second_person_and_discrepancy(db: Database) -> None:
    sorted_lot(db)
    circular_shipments.add_shipment(
        db,
        ACTOR,
        "SHP-A",
        "LOT-1",
        "REC-1",
        "recycle",
        550_000,
        "2027-02-10",
        "2027-02-20",
    )
    with pytest.raises(StateError, match="no custody handover"):
        circular_dispatch.dispatch_shipment(db, ACTOR, "SHP-A", "2027-02-10", "VEH-1")
    circular_custody.add_handover(
        db, ACTOR, "SHP-A", "PLANT-1", "CARRIER-1", "2027-02-10", 550_000, "SEAL-1"
    )
    circular_dispatch.dispatch_shipment(db, ACTOR, "SHP-A", "2027-02-10", "VEH-1")
    with pytest.raises(StateError, match="custody does not end at partner"):
        circular_dispatch.receive_shipment(db, SECOND, "SHP-A", "2027-02-12", 500_000)
    circular_custody.add_handover(
        db, ACTOR, "SHP-A", "CARRIER-1", "REC-1", "2027-02-12", 500_000, "SEAL-2"
    )
    with pytest.raises(ConflictError, match="second person"):
        circular_dispatch.receive_shipment(db, ACTOR, "SHP-A", "2027-02-12", 500_000)
    # 50,000 grams short is 909 bps: a note is required, then flagged.
    with pytest.raises(ValidationError, match="discrepancy note is required"):
        circular_dispatch.receive_shipment(db, SECOND, "SHP-A", "2027-02-12", 500_000)
    detail = circular_dispatch.receive_shipment(
        db,
        SECOND,
        "SHP-A",
        "2027-02-12",
        500_000,
        discrepancy_note="wet load dried in transit",
    )
    assert detail["discrepancy_grams"] == 50_000
    assert detail["discrepancy_bps"] == 909
    assert detail["discrepancy_flagged"] is True


def test_abandon_releases_stream_and_capacity(db: Database) -> None:
    sorted_lot(db)
    circular_shipments.add_shipment(
        db,
        ACTOR,
        "SHP-A",
        "LOT-1",
        "REC-1",
        "recycle",
        550_000,
        "2027-02-10",
        "2027-02-20",
    )
    detail = circular_dispatch.abandon_shipment(db, ACTOR, "SHP-A", "partner line down")
    assert detail["status"] == "cancelled"
    assert circular_shipments.stream_available_grams(db, 1, "recycle") == 550_000
    assert circular_partners.partner_detail(db, "REC-1")["committed_grams"] == 0
    circular_shipments.add_shipment(
        db,
        ACTOR,
        "SHP-B",
        "LOT-1",
        "REC-1",
        "recycle",
        550_000,
        "2027-02-11",
        "2027-02-20",
    )


def test_full_flow_closes_lot(db: Database) -> None:
    shipped(db)
    detail = circular_shipments.shipment_detail(db, "SHP-REC")
    assert detail["received_grams"] == 548_000
    assert detail["discrepancy_grams"] == 2_000
    assert detail["discrepancy_bps"] == 36
    assert detail["discrepancy_flagged"] is False
    assert len(detail["custody"]) == 2
    closed = circular_lots.close_lot(db, ACTOR, "LOT-1", "2027-02-15")
    assert closed["status"] == "closed"
    assert closed["received_shipment_grams"] == 1_000_000
    assert closed["partner_received_grams"] == 998_000
