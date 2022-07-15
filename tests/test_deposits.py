"""Deposits held, applied, refunded and forfeited."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import billing, deposits
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError


@pytest.fixture()
def held(db: Database) -> None:
    make_customer(db)
    deposits.receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 50000, "2027-01-01", method="bond")
    billing.generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    billing.add_invoice_line(db, ACTOR, "INV-1", "January rental", 1, 30000)
    billing.issue_invoice(db, ACTOR, "INV-1", "2027-02-01")


def test_apply_refund_and_position(db: Database, held: None) -> None:
    updated = deposits.apply_deposit(db, ACTOR, "DEP-1", "INV-1", 30000, "2027-02-05")
    assert updated["held_cents"] == 20000
    assert updated["status"] == "partly_applied"
    assert billing.get_invoice(db, "INV-1")["status"] == "paid"
    refunded = deposits.refund_deposit(db, ACTOR, "DEP-1", 20000, "2027-03-01")
    assert refunded["held_cents"] == 0
    assert refunded["status"] == "exhausted"
    position = deposits.deposit_position(db, "HTL-01")
    assert position[0]["held_cents"] == 0
    with pytest.raises(ConflictError, match="holds 0"):
        deposits.refund_deposit(db, ACTOR, "DEP-1", 1, "2027-03-02")


def test_forfeit_needs_second_person(db: Database, held: None) -> None:
    with pytest.raises(StateError, match="second person"):
        deposits.forfeit_deposit(db, ACTOR, "DEP-1", 1000, "2027-02-10", approved_by=ACTOR)
    updated = deposits.forfeit_deposit(db, ACTOR, "DEP-1", 50000, "2027-02-10", approved_by="pat")
    assert updated["status"] == "forfeited"
    assert deposits.list_deposits(db, status="forfeited")


def test_deposit_wrong_customer_invoice(db: Database, held: None) -> None:
    from conftest import make_customer as _make

    _make(db, code="HTL-02", name="Other Hotel")
    billing.generate_invoice(db, ACTOR, "INV-2", "HTL-02", "2027-01-01", "2027-01-31")
    billing.add_invoice_line(db, ACTOR, "INV-2", "Rental", 1, 1000)
    billing.issue_invoice(db, ACTOR, "INV-2", "2027-02-01")
    with pytest.raises(ConflictError, match="belongs to"):
        deposits.apply_deposit(db, ACTOR, "DEP-1", "INV-2", 1000, "2027-02-05")
    assert deposits.list_deposits(db, customer_code="HTL-01")
