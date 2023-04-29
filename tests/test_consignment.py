"""Consignment: held not owned, consumption creates the payable."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_plant
from linenloop import consignment, consumables, suppliers, valuation
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


def seed_agreement(db: Database, *, max_quantity: int = 100) -> None:
    """Seals at 250c each (250000 millicents), max 100 held at NORTH."""
    make_plant(db)
    consumables.add_consumable(db, ACTOR, "SEAL-01", "Washer seal", "spare_part", unit="piece")
    suppliers.add_supplier(db, ACTOR, "PARTCO", "Parts Co", payment_terms_days=30)
    suppliers.add_supplier_product(
        db, ACTOR, "PARTCO", "SEAL-01-P", "Seal", 250, consumable_code="SEAL-01"
    )
    consignment.add_agreement(
        db,
        ACTOR,
        "CON-1",
        "PARTCO",
        "SEAL-01",
        250000,
        "2027-01-01",
        plant_code="NORTH",
        sku="SEAL-01-P",
        max_quantity=max_quantity,
    )
    consignment.set_agreement_status(db, ACTOR, "CON-1", "active")


def test_agreement_validation(db: Database) -> None:
    seed_agreement(db)
    with pytest.raises(ConflictError):  # same supplier/consumable/plant covered
        consignment.add_agreement(
            db,
            ACTOR,
            "CON-2",
            "PARTCO",
            "SEAL-01",
            250000,
            "2027-02-01",
            plant_code="NORTH",
        )
    with pytest.raises(ConflictError):  # sku maps elsewhere
        consumables.add_consumable(db, ACTOR, "BELT-01", "Belt", "spare_part", unit="piece")
        consignment.add_agreement(
            db,
            ACTOR,
            "CON-3",
            "PARTCO",
            "BELT-01",
            1000,
            "2027-02-01",
            sku="SEAL-01-P",
        )


def test_receive_is_not_owned_stock(db: Database) -> None:
    seed_agreement(db)
    agreement = consignment.receive_consignment(db, ACTOR, "CON-1", 40, "2027-01-05")
    assert agreement["held_quantity"] == 40
    assert agreement["held_value_cents"] == 10000
    assert agreement["open_payable_cents"] == 0
    # Owned balance and FIFO valuation must not see supplier stock.
    assert consumables.balance(db, "SEAL-01", "NORTH") == 0
    (row,) = valuation.consumable_valuation(db, "NORTH", "both")
    assert row["on_hand"] == 0
    assert row["fifo_value_cents"] == 0


def test_receive_above_max_refused(db: Database) -> None:
    seed_agreement(db, max_quantity=10)
    with pytest.raises(ConflictError):
        consignment.receive_consignment(db, ACTOR, "CON-1", 11, "2027-01-05")


def test_consume_opens_payable_at_agreed_price(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 40, "2027-01-05")
    result = consignment.consume_consignment(db, ACTOR, "CON-1", 6, "CPAY-1", "2027-01-10")
    assert result["held_quantity"] == 34
    assert result["payable_cents"] == 1500
    assert result["due_on"] == "2027-02-09"  # 30-day supplier terms
    assert result["open_payable_cents"] == 1500
    (payable,) = consignment.list_payables(db, "open")
    assert payable["code"] == "CPAY-1"
    assert payable["amount_cents"] == 1500
    with pytest.raises(ConflictError):  # cannot consume more than held
        consignment.consume_consignment(db, ACTOR, "CON-1", 35, "CPAY-2", "2027-01-11")


def test_millicent_pricing_rounds_to_cents(db: Database) -> None:
    assert consignment.payable_for(1000, 250) == 250  # 0.25c per ml x 1000ml
    assert consignment.payable_for(3, 333) == 1
    assert consignment.payable_for(1, 499) == 0


def test_return_and_close_guards(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 10, "2027-01-05")
    with pytest.raises(ConflictError):  # still holding stock
        consignment.set_agreement_status(db, ACTOR, "CON-1", "closed")
    consignment.consume_consignment(db, ACTOR, "CON-1", 4, "CPAY-1", "2027-01-10")
    consignment.return_consignment(db, ACTOR, "CON-1", 6, "2027-01-12")
    with pytest.raises(ConflictError):  # open payable remains
        consignment.set_agreement_status(db, ACTOR, "CON-1", "closed")
    consignment.settle_payable(db, ACTOR, "CPAY-1", "2027-02-01", "PAY-9")
    closed = consignment.set_agreement_status(db, ACTOR, "CON-1", "closed")
    assert closed["status"] == "closed"
    with pytest.raises(StateError):
        consignment.receive_consignment(db, ACTOR, "CON-1", 1, "2027-02-02")


def test_settle_twice_refused_and_overdue(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 10, "2027-01-05")
    consignment.consume_consignment(db, ACTOR, "CON-1", 2, "CPAY-1", "2027-01-10")
    overdue = consignment.overdue_payables(db, "2027-03-01")
    assert len(overdue) == 1
    assert overdue[0]["days_overdue"] == 20
    consignment.settle_payable(db, ACTOR, "CPAY-1", "2027-03-02", "PAY-1")
    with pytest.raises(StateError):
        consignment.settle_payable(db, ACTOR, "CPAY-1", "2027-03-03", "PAY-2")
    assert consignment.overdue_payables(db, "2027-03-04") == []


def test_reconcile_shrinkage_billed(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 40, "2027-01-05")
    result = consignment.reconcile_consignment(
        db,
        ACTOR,
        "CON-1",
        37,
        "2027-01-31",
        bill_shrinkage=True,
        payable_code="CPAY-S",
    )
    assert result["variance"] == -3
    assert result["billed_cents"] == 750
    assert result["held_quantity"] == 37
    exact = consignment.reconcile_consignment(db, ACTOR, "CON-1", 37, "2027-02-28")
    assert exact["variance"] == 0


def test_reconcile_surplus_and_writeoff(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 10, "2027-01-05")
    surplus = consignment.reconcile_consignment(db, ACTOR, "CON-1", 12, "2027-01-31")
    assert surplus["variance"] == 2
    assert surplus["billed_cents"] == 0
    assert consignment.get_agreement(db, "CON-1")["held_quantity"] == 12
    writeoff = consignment.reconcile_consignment(db, ACTOR, "CON-1", 11, "2027-02-28")
    assert writeoff["variance"] == -1
    assert writeoff["billed_cents"] == 0
    kinds = [row["kind"] for row in consignment.list_movements(db, "CON-1")]
    assert kinds == ["adjustment", "adjustment", "receipt"]


def test_position_report(db: Database) -> None:
    seed_agreement(db)
    consignment.receive_consignment(db, ACTOR, "CON-1", 40, "2027-01-05")
    consignment.consume_consignment(db, ACTOR, "CON-1", 6, "CPAY-1", "2027-01-10")
    (row,) = consignment.consignment_position(db)
    assert row["supplier_code"] == "PARTCO"
    assert row["held_value_cents"] == 8500
    assert row["open_payable_cents"] == 1500
