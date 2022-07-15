"""Effective-dated tax rates and site assignment."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_customer
from linenloop import sites, tax
from linenloop.db import Database
from linenloop.errors import ConflictError, NotFoundError


@pytest.fixture()
def assigned(db: Database) -> None:
    make_customer(db)
    sites.add_site(db, ACTOR, "HTL-01", "MAIN", "Main hotel")
    tax.add_jurisdiction(db, ACTOR, "EG-VAT", "Egypt VAT", country="EG")
    tax.set_rate(db, ACTOR, "EG-VAT", 1400, "2026-01-01")
    tax.assign_site(db, ACTOR, "HTL-01", "MAIN", "EG-VAT", "2026-01-01")


def test_rate_change_closes_previous(db: Database, assigned: None) -> None:
    tax.set_rate(db, ACTOR, "EG-VAT", 1500, "2027-04-01")
    assert tax.rate_on(db, "EG-VAT", "2027-03-31")["rate_bps"] == 1400
    assert tax.rate_on(db, "EG-VAT", "2027-04-01")["rate_bps"] == 1500
    rates = tax.list_rates(db, "EG-VAT")
    assert rates[0]["effective_to"] == "2027-03-31"
    with pytest.raises(ConflictError, match="never edited"):
        tax.set_rate(db, ACTOR, "EG-VAT", 1600, "2027-04-01")


def test_site_rate_and_tax_amount(db: Database, assigned: None) -> None:
    resolved = tax.site_rate_on(db, "HTL-01", "MAIN", "2026-06-15")
    assert resolved["jurisdiction_code"] == "EG-VAT"
    amount = tax.tax_for_site(db, "HTL-01", "MAIN", "2026-06-15", 10000)
    assert amount["tax_cents"] == 1400
    with pytest.raises(NotFoundError, match="no tax jurisdiction"):
        tax.site_rate_on(db, "HTL-01", "MAIN", "2025-12-31")
    assert tax.list_jurisdictions(db)[0]["assignments"] == 1


def test_invoice_picks_up_site_rate(db: Database, assigned: None) -> None:
    from linenloop import billing

    billing.generate_invoice(db, ACTOR, "INV-T", "HTL-01", "2027-01-01", "2027-01-31")
    invoice = billing.add_invoice_line(db, ACTOR, "INV-T", "Rental", 1, 10000)
    assert invoice["tax_cents"] == 1400
    assert invoice["total_cents"] == 11400
    explicit = billing.generate_invoice(
        db, ACTOR, "INV-U", "HTL-01", "2027-02-01", "2027-02-28", tax_rate_bps=500
    )
    assert explicit["tax_cents"] == 0  # no lines yet; rate applies on recompute
    assert tax.resolve_customer_rate(db, "HTL-01", "2027-01-15")["rate_bps"] == 1400


def test_assignment_clash_and_unassigned(db: Database, assigned: None) -> None:
    with pytest.raises(ConflictError, match="already assigned"):
        tax.assign_site(db, ACTOR, "HTL-01", "MAIN", "EG-VAT", "2026-01-01")
    assert tax.contract_rate_on(db, "NOPE", "2027-01-01") is None
    assert tax.resolve_customer_rate(db, "HTL-01", "2025-01-01") is None
