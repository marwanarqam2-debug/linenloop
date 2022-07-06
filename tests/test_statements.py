"""Statement runs reconcile opening to closing."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import billing, deposits, statements
from linenloop.db import Database
from linenloop.errors import StateError


@pytest.fixture()
def activity(db: Database) -> None:
    make_customer(db)
    billing.generate_invoice(db, ACTOR, "INV-0", "HTL-01", "2026-12-01", "2026-12-31")
    billing.add_invoice_line(db, ACTOR, "INV-0", "December", 1, 10000)
    billing.issue_invoice(db, ACTOR, "INV-0", "2027-01-01")
    deposits.receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 5000, "2027-01-02")
    billing.generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    billing.add_invoice_line(db, ACTOR, "INV-1", "January", 1, 30000)
    billing.issue_invoice(db, ACTOR, "INV-1", "2027-02-01")
    deposits.apply_deposit(db, ACTOR, "DEP-1", "INV-1", 5000, "2027-02-05")
    billing.record_payment(db, ACTOR, "INV-0", 10000, "bank_transfer", "2027-02-10")


def test_statement_identity(db: Database, activity: None) -> None:
    run = statements.generate_statement_run(db, ACTOR, "STMT-2027-02", "2027-02-01", "2027-02-28")
    assert run["statements_generated"] == 1
    statement = statements.customer_statement(db, "STMT-2027-02", "HTL-01")
    assert statement["opening_cents"] == 10000
    assert statement["invoiced_cents"] == 30000
    assert statement["paid_cents"] == 15000
    assert statement["deposits_applied_cents"] == 5000
    assert statement["closing_cents"] == 25000
    assert len(statement["invoices"]) == 1
    assert len(statement["payments"]) == 2
    sent = statements.send_statement_run(db, ACTOR, "STMT-2027-02")
    assert sent["status"] == "sent"
    with pytest.raises(StateError, match="only generated"):
        statements.send_statement_run(db, ACTOR, "STMT-2027-02")
    assert statements.list_statements(db, "STMT-2027-02")[0]["closing_cents"] == 25000
