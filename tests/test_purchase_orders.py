"""Purchase orders: catalogue lines, approval segregation, overdue."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_plant
from linenloop import consumables, purchase_orders, suppliers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def seeded(db: Database) -> None:
    make_plant(db)
    consumables.add_consumable(db, ACTOR, "DET-ALK", "Alkali", "chemical", unit="ml")
    suppliers.add_supplier(db, ACTOR, "CHEMCO", "Chem Co", lead_time_days=5)
    suppliers.add_supplier_product(
        db,
        ACTOR,
        "CHEMCO",
        "ALK-25L",
        "Alkali drum",
        5000,
        unit="drum",
        consumable_code="DET-ALK",
        pack_quantity=25000,
        min_order_quantity=2,
    )


def test_order_lifecycle_and_totals(db: Database, seeded: None) -> None:
    order = purchase_orders.create_purchase_order(
        db, ACTOR, "PO-1", "CHEMCO", plant_code="NORTH", ordered_on="2027-01-04"
    )
    assert order["expected_on"] == "2027-01-09"
    with pytest.raises(ConflictError, match="minimum order"):
        purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 1)
    purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 4)
    assert purchase_orders.get_purchase_order(db, "PO-1")["total_cents"] == 20000
    with pytest.raises(ConflictError, match="second person"):
        purchase_orders.approve_purchase_order(db, ACTOR, "PO-1")
    purchase_orders.approve_purchase_order(db, "pat", "PO-1")
    with pytest.raises(StateError, match="frozen"):
        purchase_orders.add_po_line(db, ACTOR, "PO-1", "ALK-25L", 2)
    sent = purchase_orders.send_purchase_order(db, ACTOR, "PO-1")
    assert sent["status"] == "sent"
    lines = purchase_orders.list_po_lines(db, "PO-1")
    assert lines[0]["outstanding_quantity"] == 4
    overdue = purchase_orders.overdue_purchase_orders(db, "2027-01-20")
    assert overdue[0]["days_overdue"] == 11


def test_empty_order_cannot_approve_and_cancel_rules(db: Database, seeded: None) -> None:
    purchase_orders.create_purchase_order(db, ACTOR, "PO-2", "CHEMCO")
    with pytest.raises(ConflictError, match="no lines"):
        purchase_orders.approve_purchase_order(db, "pat", "PO-2")
    cancelled = purchase_orders.cancel_purchase_order(db, ACTOR, "PO-2", "duplicate")
    assert cancelled["status"] == "cancelled"
    assert [o["code"] for o in purchase_orders.list_purchase_orders(db, status="cancelled")] == [
        "PO-2"
    ]


def test_purchasing_cli_end_to_end(cli: Cli) -> None:
    cli.ok("plant", "add", "--code", "NORTH", "--name", "North")
    cli.ok("supplier", "add", "--code", "CHEMCO", "--name", "Chem Co")
    cli.ok("supplier", "list")
    cli.ok("supplier", "show", "CHEMCO")
    cli.ok("purchase-order", "create", "--code", "PO-1", "--supplier", "CHEMCO", "--plant", "NORTH")
    cli.ok("purchase-order", "list")
    assert cli("purchase-order", "approve", "PO-1", actor="pat") == 2
    cli.ok("purchase-order", "cancel", "PO-1", "--reason", "changed mind")
    cli.ok("supplier-invoice", "ageing", "--as-of", "2027-01-31")
