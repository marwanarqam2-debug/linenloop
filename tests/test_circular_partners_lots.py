"""Circular partners and lots: caps, capacity windows, composition."""

from __future__ import annotations

import pytest

from circular_seed import SECOND, lot, partners, sealed_lot
from conftest import ACTOR
from linenloop import circular_common, circular_lots, circular_partners
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_partner_activation_needs_fibre_and_live_certification(db: Database) -> None:
    circular_partners.add_partner(
        db,
        ACTOR,
        "REC-9",
        "Late Recycler",
        "chemical_recycling",
        "DE",
        100_000,
        "2027-01-01",
        "2027-06-30",
        "CERT-9",
        "2027-03-01",
    )
    with pytest.raises(StateError, match="accepts no fibres"):
        circular_partners.set_partner_status(db, ACTOR, "REC-9", "active", on="2027-01-05")
    circular_partners.add_partner_fibre(db, ACTOR, "REC-9", "polyester")
    with pytest.raises(StateError, match="certification expired"):
        circular_partners.set_partner_status(db, ACTOR, "REC-9", "active", on="2027-03-02")
    detail = circular_partners.set_partner_status(db, ACTOR, "REC-9", "active", on="2027-02-01")
    assert detail["status"] == "active"
    assert detail["fibres"] == [{"fibre_kind": "polyester", "max_share_bps": 10000}]
    assert detail["committed_grams"] == 0
    assert detail["remaining_grams"] == 100_000
    assert detail["utilisation_bps"] == 0


def test_partner_fibre_cap_and_duplicate_refused(db: Database) -> None:
    partners(db)
    with pytest.raises(ConflictError, match="already accepts cotton"):
        circular_partners.add_partner_fibre(db, ACTOR, "REC-1", "cotton")
    with pytest.raises(ValidationError, match="fibre kind"):
        circular_partners.add_partner_fibre(db, ACTOR, "REC-1", "silk")
    detail = circular_partners.partner_detail(db, "REC-1")
    caps = {row["fibre_kind"]: row["max_share_bps"] for row in detail["fibres"]}
    assert caps == {"cotton": 10000, "elastane": 500, "polyester": 10000}


def test_capacity_renewal_must_follow_current_period(db: Database) -> None:
    partners(db)
    with pytest.raises(ConflictError, match="must start after"):
        circular_partners.renew_capacity(db, ACTOR, "REC-1", 3_000_000, "2027-12-31", "2028-12-31")
    detail = circular_partners.renew_capacity(
        db, ACTOR, "REC-1", 3_000_000, "2028-01-01", "2028-12-31"
    )
    assert detail["capacity_grams"] == 3_000_000
    assert detail["capacity_start_on"] == "2028-01-01"
    assert detail["committed_grams"] == 0


def test_partner_retire_and_reinstate_lands_in_draft(db: Database) -> None:
    partners(db)
    detail = circular_partners.set_partner_status(db, ACTOR, "DISP-1", "retired")
    assert detail["status"] == "retired"
    with pytest.raises(StateError, match="retired"):
        circular_partners.add_partner_fibre(db, ACTOR, "DISP-1", "wool")
    detail = circular_partners.set_partner_status(db, ACTOR, "DISP-1", "draft")
    assert detail["status"] == "draft"
    listed = circular_partners.list_partners(db, status="active")
    assert [row["code"] for row in listed] == ["DOWN-1", "REC-1", "REUSE-1"]


def test_lot_composition_sums_and_allocates_exactly(db: Database) -> None:
    lot(db)
    detail = circular_lots.lot_detail(db, "LOT-1")
    assert detail["composition_bps"] == 10000
    grams = {row["fibre_kind"]: row["grams"] for row in detail["fibres"]}
    assert grams == {"cotton": 600_000, "elastane": 50_000, "polyester": 350_000}
    assert sum(grams.values()) == 1_000_000


def test_lot_fibre_over_declaration_refused(db: Database) -> None:
    circular_lots.add_lot(db, ACTOR, "LOT-2", "damage", "PLANT-1", "2027-02-01", 10_000, 40)
    circular_lots.add_lot_fibre(db, ACTOR, "LOT-2", "cotton", 9000)
    with pytest.raises(ValidationError, match="exactly 10000"):
        circular_lots.add_lot_fibre(db, ACTOR, "LOT-2", "wool", 1001)
    with pytest.raises(ConflictError, match="already declares cotton"):
        circular_lots.add_lot_fibre(db, ACTOR, "LOT-2", "cotton", 500)


def test_seal_is_second_person_and_needs_full_composition(db: Database) -> None:
    circular_lots.add_lot(db, ACTOR, "LOT-3", "surplus", "PLANT-1", "2027-02-01", 10_000, 40)
    circular_lots.add_lot_fibre(db, ACTOR, "LOT-3", "cotton", 9000)
    with pytest.raises(ValidationError, match="sums to 9000"):
        circular_lots.seal_lot(db, SECOND, "LOT-3", "2027-02-02")
    circular_lots.add_lot_fibre(db, ACTOR, "LOT-3", "wool", 1000)
    with pytest.raises(ConflictError, match="second person"):
        circular_lots.seal_lot(db, ACTOR, "LOT-3", "2027-02-02")
    detail = circular_lots.seal_lot(db, SECOND, "LOT-3", "2027-02-02")
    assert detail["status"] == "sealed"
    assert detail["sealed_by"] == SECOND
    with pytest.raises(StateError, match="only while received"):
        circular_lots.add_lot_fibre(db, ACTOR, "LOT-3", "linen", 1)


def test_allocate_grams_largest_remainder() -> None:
    # 100003 grams at thirds-ish shares: floors plus leftover grams
    # to the largest remainders, parts summing to the total.
    allocated = dict(
        circular_common.allocate_grams(100_003, [("cotton", 3333), ("wool", 3333), ("linen", 3334)])
    )
    assert sum(allocated.values()) == 100_003
    assert allocated == {"cotton": 33_331, "wool": 33_331, "linen": 33_341}
    with pytest.raises(ValidationError, match="exactly 10000"):
        circular_common.allocate_grams(100, [("cotton", 5000)])


def test_sealed_lot_listing_and_close_guard(db: Database) -> None:
    sealed_lot(db)
    listed = circular_lots.list_lots(db, status="sealed", source="end_of_contract")
    assert [row["code"] for row in listed] == ["LOT-1"]
    with pytest.raises(StateError, match="not sorted"):
        circular_lots.close_lot(db, ACTOR, "LOT-1", "2027-02-10")
