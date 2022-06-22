"""Three-way match: variances, dispute, approval, payment, ageing."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_chemco, make_plant, sent_chemco_order
from linenloop import receipts, supplier_invoices
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def received_order(db: Database) -> None:
    make_plant(db)
    make_chemco(db)
    sent_chemco_order(db)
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


def test_invoice_guards(db: Database, received_order: None) -> None:
    with pytest.raises(ConflictError, match="at least one line"):
        supplier_invoices.record_supplier_invoice(
            db, ACTOR, "SINV-X", "CHEMCO", "INV-X", "2027-01-09", {}
        )
    with pytest.raises(ConflictError, match="not on purchase order"):
        supplier_invoices.record_supplier_invoice(
            db,
            ACTOR,
            "SINV-X",
            "CHEMCO",
            "INV-X",
            "2027-01-09",
            {"NOPE": (1, 100)},
            purchase_order_code="PO-1",
        )
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-NOPO",
        "CHEMCO",
        "INV-NOPO",
        "2027-01-09",
        {"ALK-25L": (1, 5000)},
    )
    with pytest.raises(ConflictError, match="no purchase order"):
        supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-NOPO")
    free = supplier_invoices.MatchLine("FREE", 1, 1, 1, 0, 100)
    assert supplier_invoices.match_variances([free])
