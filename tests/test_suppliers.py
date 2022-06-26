"""Suppliers and catalogue pricing."""

from __future__ import annotations

import pytest

from conftest import ACTOR
from linenloop import suppliers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def test_supplier_lifecycle_and_open_order_guard(db: Database) -> None:
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co", payment_terms_days=45, lead_time_days=5)
    assert suppliers.get_supplier(db, "CHEMCO")["payment_terms_days"] == 45
    suppliers.set_supplier_status(db, ACTOR, "CHEMCO", "suspended")
    with pytest.raises(StateError, match="ordering is closed"):
        suppliers.require_active_supplier(db, "CHEMCO")
    suppliers.set_supplier_status(db, ACTOR, "CHEMCO", "active")
    assert suppliers.list_suppliers(db, status="active")[0]["products"] == 0
    with pytest.raises(ConflictError, match="already exists"):
        suppliers.add_supplier(db, ACTOR, "CHEMCO", "Again")


def test_catalogue_pack_pricing_and_cheapest_source(db: Database) -> None:
    # Raw consumable row: the consumables domain lands in the next slice,
    # and the catalogue mapping must work against the table either way.
    with db.write():
        db.execute(
            "INSERT INTO consumables (code, name, category, unit, created_at)"
            " VALUES ('DET-ALK', 'Alkali detergent', 'chemical', 'ml', '2026-12-24')"
        )
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co")
    suppliers.add_supplier(db, ACTOR, "BULKCO", "Bulk Co")
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "ALK-25L",
        "Alkali 25L drum",
        5000,
        unit="drum",
        consumable_code="DET-ALK",
        pack_quantity=25000,
    )
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "BULKCO",
        "ALK-200L",
        "Alkali 200L barrel",
        32000,
        unit="barrel",
        consumable_code="DET-ALK",
        pack_quantity=200000,
    )
    offers = suppliers.cheapest_source(db, "DET-ALK")
    assert [o["supplier_code"] for o in offers] == ["BULKCO", "CHEMCO"]
    assert offers[0]["cost_per_unit_cents"] == pytest.approx(0.16)
    assert suppliers.get_supplier_product(db, "CHEMCO", "ALK-25L")["pack_quantity"] == 25000
    with pytest.raises(ConflictError, match="already lists"):
        suppliers.add_supplier_product(db, ACTOR, "CHEMCO", "ALK-25L", "Again", 1)


def test_supplier_close_and_mapping_guards(db: Database) -> None:
    from conftest import make_chemco, make_plant, sent_chemco_order

    make_plant(db)
    make_chemco(db)
    sent_chemco_order(db)
    with pytest.raises(ConflictError, match="open purchase order"):
        suppliers.set_supplier_status(db, ACTOR, "CHEMCO", "closed")
    with pytest.raises(ConflictError, match="not both"):
        suppliers.add_supplier_product(
            db,
            ACTOR,
            "CHEMCO",
            "X-1",
            "Both",
            100,
            consumable_code="DET-ALK",
            item_code="SHEET",
        )
    with pytest.raises(Exception, match="does not list sku"):
        suppliers.get_supplier_product(db, "CHEMCO", "NOPE")
