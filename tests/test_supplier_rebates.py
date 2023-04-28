"""Supplier contracts, rebate accrual from documents, and claims."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_chemco, make_plant, sent_chemco_order
from linenloop import receipts, supplier_invoices, supplier_rebates
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def seed_contract(db: Database, basis: str = "invoices") -> None:
    make_plant(db)
    make_chemco(db)
    supplier_rebates.add_contract(
        db,
        ACTOR,
        "SC-1",
        "CHEMCO",
        "2027 volume rebate",
        "2027-01-01",
        "2027-12-31",
        basis=basis,
    )
    supplier_rebates.add_tier(db, ACTOR, "SC-1", 10000, 200)
    supplier_rebates.add_tier(db, ACTOR, "SC-1", 50000, 350)
    supplier_rebates.set_contract_status(db, ACTOR, "SC-1", "active")


def seed_invoice(db: Database, quantity: int = 4, tax_cents: int = 1000) -> None:
    """PO-1 for drums at 5000c, fully received, invoiced, matched."""
    sent_chemco_order(db, quantity=quantity)
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": quantity}, "2027-01-08")
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-01-09",
        {"ALK-25L": (quantity, 5000)},
        purchase_order_code="PO-1",
        tax_cents=tax_cents,
    )
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")


def test_contract_lifecycle_and_tiers(db: Database) -> None:
    make_chemco(db)
    contract = supplier_rebates.add_contract(
        db, ACTOR, "SC-1", "CHEMCO", "Rebate", "2027-01-01", "2027-12-31"
    )
    assert contract["status"] == "draft"
    with pytest.raises(ConflictError):
        supplier_rebates.set_contract_status(db, ACTOR, "SC-1", "active")
    supplier_rebates.add_tier(db, ACTOR, "SC-1", 10000, 200)
    with pytest.raises(ConflictError):  # rate falls as spend rises
        supplier_rebates.add_tier(db, ACTOR, "SC-1", 20000, 100)
    with pytest.raises(ConflictError):  # duplicate threshold
        supplier_rebates.add_tier(db, ACTOR, "SC-1", 10000, 300)
    active = supplier_rebates.set_contract_status(db, ACTOR, "SC-1", "active")
    assert active["tiers"] == 1
    assert supplier_rebates.contract_tiers(db, "SC-1")[0]["rate_bps"] == 200


def test_spend_from_matched_invoices_net_of_tax(db: Database) -> None:
    seed_contract(db)
    seed_invoice(db)  # 4 * 5000 + 1000 tax; spend basis excludes tax
    spend = supplier_rebates.contract_spend(db, "SC-1", "2027-01-01", "2027-03-31")
    assert spend["spend_cents"] == 20000
    assert spend["documents"] == 1
    assert spend["rate_bps"] == 200
    assert spend["rebate_cents"] == 400
    assert spend["next_tier_gap_cents"] == 30000
    assert spend["rebate_at_next_tier_cents"] == 1750


def test_spend_ignores_unmatched_invoices(db: Database) -> None:
    seed_contract(db)
    sent_chemco_order(db, quantity=4)
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-01-09",
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
    )  # status received, never matched
    spend = supplier_rebates.contract_spend(db, "SC-1", "2027-01-01", "2027-03-31")
    assert spend["spend_cents"] == 0
    assert spend["rebate_cents"] == 0


def test_spend_from_receipts_basis(db: Database) -> None:
    seed_contract(db, basis="receipts")
    sent_chemco_order(db, quantity=4)
    receipts.record_receipt(
        db,
        ACTOR,
        "GR-1",
        "PO-1",
        {"ALK-25L": 3},
        "2027-01-08",
        rejected={"ALK-25L": 1},
        rejection_reason="leaking",
    )
    spend = supplier_rebates.contract_spend(db, "SC-1", "2027-01-01", "2027-03-31")
    assert spend["spend_cents"] == 15000  # accepted only, at ordered price
    assert spend["rebate_cents"] == 300


def test_period_outside_contract_refused(db: Database) -> None:
    seed_contract(db)
    with pytest.raises(ConflictError):
        supplier_rebates.contract_spend(db, "SC-1", "2026-01-01", "2027-03-31")


def test_accrue_and_refresh(db: Database) -> None:
    seed_contract(db)
    seed_invoice(db)
    accrual = supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    assert accrual["accrued_cents"] == 400
    assert accrual["spend_cents"] == 20000
    again = supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    assert again["id"] == accrual["id"]  # refresh, not a second row
    assert len(supplier_rebates.list_accruals(db, "SC-1")) == 1


def test_accrue_requires_active_contract(db: Database) -> None:
    make_chemco(db)
    supplier_rebates.add_contract(db, ACTOR, "SC-1", "CHEMCO", "Rebate", "2027-01-01", "2027-12-31")
    with pytest.raises(StateError):
        supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")


def test_claim_lifecycle_capped_at_accrual(db: Database) -> None:
    seed_contract(db)
    seed_invoice(db)
    supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    with pytest.raises(ConflictError):
        supplier_rebates.add_claim(db, ACTOR, "CLM-1", "SC-1", "2027-01-01", "2027-03-31", 401)
    claim = supplier_rebates.add_claim(db, ACTOR, "CLM-1", "SC-1", "2027-01-01", "2027-03-31", 400)
    assert claim["status"] == "draft"
    with pytest.raises(ConflictError):  # nothing unclaimed left
        supplier_rebates.add_claim(db, ACTOR, "CLM-2", "SC-1", "2027-01-01", "2027-03-31", 1)
    with pytest.raises(StateError):  # cannot settle a draft
        supplier_rebates.set_claim_status(db, ACTOR, "CLM-1", "settled", settlement_ref="CR-1")
    supplier_rebates.set_claim_status(db, ACTOR, "CLM-1", "submitted", on="2027-04-05")
    with pytest.raises(ConflictError):  # settlement needs a reference
        supplier_rebates.set_claim_status(db, ACTOR, "CLM-1", "settled")
    settled = supplier_rebates.set_claim_status(
        db, ACTOR, "CLM-1", "settled", on="2027-04-20", settlement_ref="CR-77"
    )
    assert settled["status"] == "settled"
    assert settled["settlement_ref"] == "CR-77"
    with pytest.raises(ConflictError):  # settled accrual cannot recompute
        supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")


def test_rejected_claim_frees_accrual(db: Database) -> None:
    seed_contract(db)
    seed_invoice(db)
    supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    supplier_rebates.add_claim(db, ACTOR, "CLM-1", "SC-1", "2027-01-01", "2027-03-31", 400)
    supplier_rebates.set_claim_status(db, ACTOR, "CLM-1", "rejected")
    claim = supplier_rebates.add_claim(db, ACTOR, "CLM-2", "SC-1", "2027-01-01", "2027-03-31", 400)
    assert claim["status"] == "draft"
    assert len(supplier_rebates.list_claims(db, contract_code="SC-1")) == 2


def test_summary_and_expiring(db: Database) -> None:
    seed_contract(db)
    seed_invoice(db)
    supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    (row,) = supplier_rebates.rebate_summary(db)
    assert row["accrued_cents"] == 400
    assert row["open_claims_cents"] == 0
    assert row["settled_cents"] == 0
    expiring = supplier_rebates.expiring_contracts(db, "2027-12-15", 30)
    assert [entry["code"] for entry in expiring] == ["SC-1"]
    assert expiring[0]["days_left"] == 16
    assert supplier_rebates.expiring_contracts(db, "2027-06-01", 30) == []
