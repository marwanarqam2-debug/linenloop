"""Three-way match: variances, dispute, approval, payment, ageing."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import (
    consumables,
    purchase_orders,
    receipts,
    supplier_invoices,
    suppliers,
)
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def received_order(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co", payment_terms_days=30)
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "ALK-25L",
        "Drum",
        5000,
        unit="drum",
        consumable_code="DET-ALK",
        pack_quantity=25000,
    )
    purchase_orders.create_purchase_order(db, ACTOR, "PO-1", "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 4)
    purchase_orders.approve_purchase_order(db, "pat", "PO-1")
    purchase_orders.send_purchase_order(db, ACTOR, "PO-1", ordered_on="2027-01-04")
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": 4}, "2027-01-08")


def test_matched_invoice_approved_and_paid(db: Database, received_order: None) -> None:
    invoice = supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-01-09",
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
        tax_cents=1000,
    )
    assert invoice["amount_cents"] == 21000
    assert invoice["due_on"] == "2027-02-08"
    matched = supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")
    assert matched["status"] == "matched"
    assert matched["match_detail"] == ""
    supplier_invoices.approve_supplier_invoice(db, "pat", "SINV-1")
    partial = supplier_invoices.pay_supplier_invoice(
        db, ACTOR, "SPAY-1", "SINV-1", 11000, "2027-01-20"
    )
    assert partial["balance_cents"] == 10000
    assert partial["status"] == "approved"
    paid = supplier_invoices.pay_supplier_invoice(
        db, ACTOR, "SPAY-2", "SINV-1", 10000, "2027-01-25"
    )
    assert paid["status"] == "paid"
    assert paid["balance_cents"] == 0


def test_variances_dispute_the_invoice(db: Database, received_order: None) -> None:
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-2",
        "CHEMCO",
        "INV-901",
        "2027-01-09",
        {"ALK-25L": (5, 5500)},
        purchase_order_code="PO-1",
    )
    disputed = supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-2")
    assert disputed["status"] == "disputed"
    assert "invoiced 5 but only 4 received" in disputed["match_detail"]
    assert "drifts 1000bps" in disputed["match_detail"]
    with pytest.raises(StateError, match="cannot move"):
        supplier_invoices.approve_supplier_invoice(db, "pat", "SINV-2")
    with pytest.raises(StateError, match="only approved"):
        supplier_invoices.pay_supplier_invoice(db, ACTOR, "SPAY-9", "SINV-2", 1, "2027-01-20")


def test_invoice_recording_guards_and_ageing(db: Database, received_order: None) -> None:
    with pytest.raises(ConflictError, match="does not equal"):
        supplier_invoices.record_supplier_invoice(
            db,
            ACTOR,
            "SINV-3",
            "CHEMCO",
            "INV-902",
            "2027-01-09",
            {"ALK-25L": (4, 5000)},
            purchase_order_code="PO-1",
            amount_cents=1,
        )
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-3",
        "CHEMCO",
        "INV-902",
        "2027-01-09",
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
    )
    with pytest.raises(ConflictError, match="already recorded"):
        supplier_invoices.record_supplier_invoice(
            db,
            ACTOR,
            "SINV-4",
            "CHEMCO",
            "INV-902",
            "2027-01-09",
            {"ALK-25L": (4, 5000)},
            purchase_order_code="PO-1",
        )
    ageing = {row["bucket"]: row for row in supplier_invoices.payables_ageing(db, "2027-03-01")}
    assert ageing["1_30_days"]["balance_cents"] == 20000
    assert ageing["not_due"]["invoices"] == 0
