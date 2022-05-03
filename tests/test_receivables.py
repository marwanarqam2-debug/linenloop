from __future__ import annotations

import pytest

from conftest import run_delivery, seed_contract_stock
from linenloop import receivables
from linenloop.billing import generate_invoice, get_invoice, issue_invoice, mark_overdue
from linenloop.db import Database
from linenloop.errors import ConflictError, ValidationError


def issued_invoice(db: Database, code: str = "INV-1", quantity: int = 10) -> None:
    seed_contract_stock(db)
    run_delivery(
        db,
        "D-1",
        "2027-01-11",
        (("deliver", quantity),),
        delivered={"SHT-Q": quantity},
    )
    generate_invoice(db, "sam", code, "HTL-01", "2027-01-01", "2027-01-31")
    issue_invoice(db, "sam", code, "2027-02-01")


def test_credit_note_reduces_balance_and_settles(db: Database) -> None:
    issued_invoice(db)
    assert get_invoice(db, "INV-1")["balance_cents"] == 1850
    receivables.issue_credit_note(db, "sam", "CN-1", "INV-1", 850, "short delivery")
    invoice = get_invoice(db, "INV-1")
    assert invoice["credit_cents"] == 850
    assert invoice["balance_cents"] == 1000
    with pytest.raises(ConflictError, match="exceeds"):
        receivables.issue_credit_note(db, "sam", "CN-2", "INV-1", 1001, "too much")
    receivables.issue_credit_note(db, "sam", "CN-3", "INV-1", 1000, "goodwill")
    assert get_invoice(db, "INV-1")["status"] == "paid"
    receivables.void_credit_note(db, "sam", "CN-3")
    assert get_invoice(db, "INV-1")["status"] == "issued"
    assert get_invoice(db, "INV-1")["balance_cents"] == 1000


def test_dunning_escalates_once_per_level(db: Database) -> None:
    issued_invoice(db)
    mark_overdue(db, "sam", "2027-03-05")
    events = receivables.run_dunning(db, "sam", "2027-03-05")
    assert len(events) == 1
    assert events[0]["level"] == 1
    assert receivables.run_dunning(db, "sam", "2027-03-06") == []
    later = receivables.run_dunning(db, "sam", "2027-04-15")
    assert later and later[0]["level"] == 3
    history = receivables.dunning_history(db, "INV-1")
    assert [row["level"] for row in history] == [1, 3]


def test_payment_allocation_oldest_first_and_credit(db: Database) -> None:
    issued_invoice(db)
    generate_invoice(db, "sam", "INV-2", "HTL-01", "2027-02-01", "2027-02-28")
    from linenloop.billing import add_invoice_line

    add_invoice_line(db, "sam", "INV-2", "Delivery fee", 1, 500)
    issue_invoice(db, "sam", "INV-2", "2027-03-01")
    payment = receivables.record_customer_payment(
        db, "sam", "PAY-1", "HTL-01", 3000, "bank_transfer", "2027-03-05"
    )
    assert payment["allocated_cents"] == 2350
    assert payment["unallocated_cents"] == 650
    assert get_invoice(db, "INV-1")["status"] == "paid"
    assert get_invoice(db, "INV-2")["status"] == "paid"
    assert receivables.customer_credit_cents(db, "HTL-01") == 650


def test_explicit_allocation_is_validated(db: Database) -> None:
    issued_invoice(db)
    with pytest.raises(ConflictError, match="exceeds"):
        receivables.record_customer_payment(
            db,
            "sam",
            "PAY-9",
            "HTL-01",
            5000,
            "card",
            "2027-03-05",
            allocations={"INV-1": 9999},
        )
    with pytest.raises(ValidationError):
        receivables.issue_credit_note(db, "sam", "CN-X", "INV-1", 10, "")
    summary = receivables.receivables_summary(db, "2027-03-20")
    assert summary["total_cents"] == 1850
    assert summary["buckets_cents"]["1_30"] == 1850
