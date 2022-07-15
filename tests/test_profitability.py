"""Customer profitability contribution maths."""

from __future__ import annotations

from conftest import ACTOR, make_customer
from linenloop import billing, deposits, profitability
from linenloop.db import Database


def test_contribution(db: Database) -> None:
    make_customer(db)
    billing.generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    billing.add_invoice_line(db, ACTOR, "INV-1", "Rental", 1, 100000)
    billing.issue_invoice(db, ACTOR, "INV-1", "2027-02-01")
    deposits.receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 5000, "2027-01-01")
    deposits.forfeit_deposit(db, ACTOR, "DEP-1", 5000, "2027-02-15", approved_by="pat")
    rows = profitability.customer_profitability(db, "2027-02-01", "2027-02-28")
    assert rows[0]["net_revenue_cents"] == 100000
    assert rows[0]["contribution_cents"] == 105000
    assert rows[0]["contribution_percent"] == 105.0
    assert profitability.plant_unit_costs(db, "2027-02-01", "2027-02-28") == []
