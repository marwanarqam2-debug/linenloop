"""Exposure, tax liability, renewal pipeline, deposit ageing."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_contract, make_customer, make_item
from linenloop import billing, commercial_reports, deposits, sites, tax
from linenloop.db import Database


@pytest.fixture()
def books(db: Database) -> None:
    make_customer(db, credit_limit_cents=100000)
    make_item(db)
    make_contract(db, ends_on="2027-06-30")
    sites.add_site(db, ACTOR, "HTL-01", "MAIN", "Main")
    tax.add_jurisdiction(db, ACTOR, "EG-VAT", "Egypt VAT")
    tax.set_rate(db, ACTOR, "EG-VAT", 1400, "2026-01-01")
    tax.assign_site(db, ACTOR, "HTL-01", "MAIN", "EG-VAT", "2026-01-01")
    deposits.receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 20000, "2025-01-01")
    billing.generate_invoice(
        db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31", tax_rate_bps=1400
    )
    billing.add_invoice_line(db, ACTOR, "INV-1", "Rental", 1, 50000, tax_rate_bps=1400)
    billing.issue_invoice(db, ACTOR, "INV-1", "2027-02-01")


def test_exposure_and_tax(db: Database, books: None) -> None:
    exposure = commercial_reports.net_exposure(db)[0]
    assert exposure["outstanding_cents"] == 57000
    assert exposure["deposits_held_cents"] == 20000
    assert exposure["net_exposure_cents"] == 37000
    liability = commercial_reports.tax_liability(db, "2027-02-01", "2027-02-28")
    assert liability[0]["jurisdiction_code"] == "EG-VAT"
    assert liability[0]["tax_cents"] == 7000


def test_pipeline_and_ageing(db: Database, books: None) -> None:
    pipeline = commercial_reports.renewal_pipeline(db, within_days=3650)
    assert pipeline[0]["contract_code"] == "C-1"
    assert pipeline[0]["weekly_par_value_cents"] == 100 * 185
    ageing = commercial_reports.deposit_ageing(db, "2027-06-01")
    assert ageing[0]["age_bucket"] == "over 2y"
    assert ageing[0]["held_cents"] == 20000
