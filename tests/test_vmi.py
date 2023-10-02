"""VMI agreements, replenishment proposals and compliance scoring."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_consumable, make_plant, make_supplier_offer
from linenloop import consumables, purchase_orders, vmi, vmi_proposals
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def seed_agreement(db: Database, on_hand: int = 5) -> None:
    """Bags: min 20, max 100 at NORTH; pack of 10 at 300c."""
    make_plant(db)
    make_consumable(db, "PKG-BAG", "Bags", "packaging")
    if on_hand:
        consumables.receive_consumable(
            db, ACTOR, "PKG-BAG", on_hand, total_cost_cents=150, plant_code="NORTH"
        )
    make_supplier_offer(
        db,
        "PACKCO",
        "Pack Co",
        "BAG-10",
        "Bag pack",
        300,
        "PKG-BAG",
        lead_time_days=3,
        pack_quantity=10,
    )
    vmi.add_agreement(
        db,
        ACTOR,
        "VMI-1",
        "PACKCO",
        "PKG-BAG",
        "BAG-10",
        20,
        100,
        "2027-01-01",
        plant_code="NORTH",
    )
    vmi.set_agreement_status(db, ACTOR, "VMI-1", "active")


def test_agreement_validation(db: Database) -> None:
    seed_agreement(db)
    with pytest.raises(ConflictError):  # consumable already managed at plant
        vmi.add_agreement(
            db,
            ACTOR,
            "VMI-2",
            "PACKCO",
            "PKG-BAG",
            "BAG-10",
            5,
            50,
            "2027-02-01",
            plant_code="NORTH",
        )
    consumables.add_consumable(db, ACTOR, "PKG-BOX", "Boxes", "packaging", unit="piece")
    with pytest.raises(ConflictError):  # max must exceed min
        vmi.add_agreement(db, ACTOR, "VMI-3", "PACKCO", "PKG-BOX", "BAG-10", 50, 50, "2027-02-01")


def test_generate_proposal_to_max(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    (proposal,) = vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10")
    assert proposal["code"] == "PROP-1"
    assert proposal["packs"] == 10  # ceil((100 - 5) / 10)
    assert proposal["on_hand"] == 5
    assert proposal["estimated_cost_cents"] == 3000
    # Generating again must not double-order while a proposal is open.
    assert vmi_proposals.generate_proposals(db, ACTOR, "PROP2", "2027-01-11") == []


def test_generate_quiet_in_band(db: Database) -> None:
    seed_agreement(db, on_hand=50)
    assert vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10") == []


def test_generate_counts_on_order(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    purchase_orders.create_purchase_order(db, ACTOR, "PO-1", "PACKCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "BAG-10", 2)
    purchase_orders.approve_purchase_order(db, "pat", "PO-1")
    # Projected 5 + 20 = 25, at or above min 20: no proposal.
    assert vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10") == []


def test_record_supplier_proposal_flags_overfill(db: Database) -> None:
    seed_agreement(db, on_hand=50)
    proposal = vmi_proposals.record_proposal(db, ACTOR, "PROP-S", "VMI-1", 6, "2027-01-10")
    assert proposal["projected_quantity"] == 110
    assert proposal["exceeds_max"] is True
    small = vmi_proposals.record_proposal(db, ACTOR, "PROP-T", "VMI-1", 2, "2027-01-10")
    assert small["exceeds_max"] is False


def test_decide_and_convert(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    (proposal,) = vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10")
    with pytest.raises(StateError):  # not yet accepted
        vmi_proposals.convert_proposal(db, ACTOR, "PROP-1", "PO-VMI")
    accepted = vmi_proposals.decide_proposal(db, "pat", "PROP-1", accept=True)
    assert accepted["status"] == "accepted"
    assert accepted["decided_by"] == "pat"
    with pytest.raises(StateError):
        vmi_proposals.decide_proposal(db, "pat", "PROP-1", accept=False)
    converted = vmi_proposals.convert_proposal(
        db, ACTOR, "PROP-1", "PO-VMI", ordered_on="2027-01-12"
    )
    assert converted["status"] == "converted"
    assert converted["purchase_order_code"] == "PO-VMI"
    order = purchase_orders.get_purchase_order(db, "PO-VMI")
    assert order["status"] == "draft"
    assert order["total_cents"] == 3000
    assert proposal["packs"] == 10


def test_reject_proposal(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10")
    rejected = vmi_proposals.decide_proposal(db, "pat", "PROP-1", accept=False)
    assert rejected["status"] == "rejected"
    # A rejected proposal no longer blocks regeneration.
    assert len(vmi_proposals.generate_proposals(db, ACTOR, "PROP2", "2027-01-12")) == 1


def test_compliance_below_min_score(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    (row,) = vmi_proposals.compliance_report(db)
    assert row["band"] == "below_min"
    assert row["projected_quantity"] == 5
    assert row["score_bps"] == 5500  # 10000 - 6000 * 15/20
    assert row["open_proposals"] == 0


def test_compliance_in_band_and_above_max(db: Database) -> None:
    seed_agreement(db, on_hand=50)
    (row,) = vmi_proposals.compliance_report(db)
    assert row["band"] == "in_band"
    assert row["score_bps"] == 10000
    consumables.receive_consumable(db, ACTOR, "PKG-BAG", 100, plant_code="NORTH")
    (row,) = vmi_proposals.compliance_report(db)
    assert row["band"] == "above_max"
    assert row["score_bps"] == 8125  # 10000 - 3000 * 50/80


def test_close_blocked_by_open_proposal(db: Database) -> None:
    seed_agreement(db, on_hand=5)
    vmi_proposals.generate_proposals(db, ACTOR, "PROP", "2027-01-10")
    with pytest.raises(ConflictError):
        vmi.set_agreement_status(db, ACTOR, "VMI-1", "closed")
    vmi_proposals.decide_proposal(db, "pat", "PROP-1", accept=False)
    closed = vmi.set_agreement_status(db, ACTOR, "VMI-1", "closed")
    assert closed["status"] == "closed"
    assert vmi_proposals.list_proposals(db, agreement_code="VMI-1")[0]["status"] == "rejected"
