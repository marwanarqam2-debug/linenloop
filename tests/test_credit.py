"""Credit scoring: pure behaviour maths and persisted assessments."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import billing, credit, customers
from linenloop.db import Database
from linenloop.errors import StateError


def test_pure_scoring_bands() -> None:
    prime = credit.score_behaviour(
        invoices_settled=20,
        average_days_late=-2,
        overdue_share_percent=0,
        utilisation_percent=20,
        current_limit_cents=100000,
        monthly_revenue_cents=50000,
    )
    assert prime.band == "prime"
    assert prime.recommended_limit_cents == 150000
    poor = credit.score_behaviour(
        invoices_settled=2,
        average_days_late=45,
        overdue_share_percent=80,
        utilisation_percent=100,
        current_limit_cents=100000,
        monthly_revenue_cents=50000,
    )
    assert poor.band == "restricted"
    assert poor.recommended_limit_cents <= 100000
    assert sum(poor.components.values()) == poor.score


@pytest.fixture()
def payer(db: Database) -> None:
    make_customer(db, credit_limit_cents=100000)
    for index in range(3):
        code = f"INV-{index}"
        billing.generate_invoice(
            db, ACTOR, code, "HTL-01", f"2027-0{index + 1}-01", f"2027-0{index + 1}-28"
        )
        billing.add_invoice_line(db, ACTOR, code, "Rental", 1, 40000)
        billing.issue_invoice(db, ACTOR, code, f"2027-0{index + 2}-01")
        billing.record_payment(db, ACTOR, code, 40000, "bank_transfer", f"2027-0{index + 2}-20")


def test_assessment_and_apply(db: Database, payer: None) -> None:
    facts = credit.behaviour(db, "HTL-01")
    assert facts["invoices_settled"] == 3
    assert facts["average_days_late"] < 0
    assessment = credit.assess_credit(db, ACTOR, "CR-1", "HTL-01", "2027-05-01")
    assert assessment["score"] >= 70
    assert assessment["factors"]["components"]["punctuality"] == 40
    with pytest.raises(StateError, match="own credit"):
        credit.apply_recommended_limit(db, ACTOR, "CR-1")
    applied = credit.apply_recommended_limit(db, "pat", "CR-1")
    assert (
        customers.get_customer(db, "HTL-01")["credit_limit_cents"] == applied["credit_limit_cents"]
    )
    assert credit.latest_assessment(db, "HTL-01")["code"] == "CR-1"
    assert credit.credit_watchlist(db) == []
