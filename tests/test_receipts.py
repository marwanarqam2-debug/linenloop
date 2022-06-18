"""Goods receipts: partial, rejection, over-receipt, stock entry."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_item, make_plant
from linenloop import consumables, inventory, purchase_orders, receipts, suppliers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


@pytest.fixture()
def sent_order(db: Database) -> None:
    make_plant(db)
    make_item(db)
    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co")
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
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "SHT-BALE",
        "Sheet bale",
        24000,
        unit="bale",
        item_code="SHT-Q",
        pack_quantity=50,
    )
    purchase_orders.create_purchase_order(db, ACTOR, "PO-1", "CHEMCO", plant_code="NORTH")
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 4)
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "SHT-BALE", 2)
    purchase_orders.approve_purchase_order(db, "pat", "PO-1")
    purchase_orders.send_purchase_order(db, ACTOR, "PO-1", ordered_on="2027-01-04")


def test_partial_then_complete_receipt_stocks_goods(db: Database, sent_order: None) -> None:
    receipts.record_receipt(
        db,
        ACTOR,
        "GR-1",
        "PO-1",
        {"ALK-25L": 3},
        "2027-01-08",
        rejected={"ALK-25L": 1},
        rejection_reason="leaking drum",
    )
    assert purchase_orders.get_purchase_order(db, "PO-1")["status"] == "partially_received"
    assert consumables.balance(db, "DET-ALK", "NORTH") == 75000
    receipts.record_receipt(db, ACTOR, "GR-2", "PO-1", {"ALK-25L": 1, "SHT-BALE": 2}, "2027-01-10")
    assert purchase_orders.get_purchase_order(db, "PO-1")["status"] == "received"
    assert consumables.balance(db, "DET-ALK", "NORTH") == 100000
    assert inventory.pool_balance(db, "SHT-Q", "plant", plant_code="NORTH") == 100
    listed = receipts.list_receipts(db, "PO-1")
    assert [(r["accepted"], r["rejected"]) for r in listed] == [(3, 1), (3, 0)]
    assert receipts.list_receipt_lines(db, "GR-1")[0]["rejection_reason"] == "leaking drum"


def test_receipt_guards(db: Database, sent_order: None) -> None:
    with pytest.raises(ConflictError, match="exceeds"):
        receipts.record_receipt(db, ACTOR, "GR-X", "PO-1", {"ALK-25L": 5}, "2027-01-08")
    with pytest.raises(ValidationError, match="rejection reason"):
        receipts.record_receipt(
            db, ACTOR, "GR-X", "PO-1", {}, "2027-01-08", rejected={"ALK-25L": 1}
        )
    with pytest.raises(ConflictError, match="no line"):
        receipts.record_receipt(db, ACTOR, "GR-X", "PO-1", {"NOPE": 1}, "2027-01-08")
    purchase_orders.create_purchase_order(db, ACTOR, "PO-2", "CHEMCO")
    with pytest.raises(StateError, match="sent order"):
        receipts.record_receipt(db, ACTOR, "GR-Y", "PO-2", {"ALK-25L": 1}, "2027-01-08")
