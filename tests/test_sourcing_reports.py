"""Sourcing digest reports: concentration, conversion, yield, exposure."""

from __future__ import annotations

import pytest

from conftest import ACTOR, make_chemco, make_plant, sent_chemco_order
from linenloop import receipts, sourcing_reports, supplier_invoices, supplier_rebates
from linenloop.db import Database
from linenloop.errors import ValidationError


def seed_matched_invoice(db: Database) -> None:
    make_plant(db)
    make_chemco(db)
    sent_chemco_order(db, quantity=4)
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": 4}, "2027-01-08")
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-01-09",
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
        tax_cents=1000,
    )
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")


def test_spend_concentration_single_supplier(db: Database) -> None:
    seed_matched_invoice(db)
    report = sourcing_reports.spend_concentration(db, "2027-01-01", "2027-03-31")
    # 4 drums at 5000c net of tax, all with one supplier.
    assert report["total_spend_cents"] == 20000
    assert report["supplier_count"] == 1
    assert report["herfindahl_bps"] == 10000
    assert report["concentrated"] is True
    assert report["suppliers"][0]["share_bps"] == 10000


def test_spend_concentration_empty_and_bad_period(db: Database) -> None:
    report = sourcing_reports.spend_concentration(db, "2027-01-01", "2027-01-31")
    assert report["total_spend_cents"] == 0
    assert report["herfindahl_bps"] == 0
    assert report["concentrated"] is False
    with pytest.raises(ValidationError):
        sourcing_reports.spend_concentration(db, "2027-02-01", "2027-01-01")


def test_rebate_yield_and_unclaimed(db: Database) -> None:
    seed_matched_invoice(db)
    supplier_rebates.add_contract(
        db, ACTOR, "SC-1", "CHEMCO", "2027 rebate", "2027-01-01", "2027-12-31"
    )
    supplier_rebates.add_tier(db, ACTOR, "SC-1", 10000, 200)
    supplier_rebates.set_contract_status(db, ACTOR, "SC-1", "active")
    supplier_rebates.accrue_rebate(db, ACTOR, "SC-1", "2027-01-01", "2027-03-31")
    rows = sourcing_reports.rebate_yield(db)
    assert len(rows) == 1
    assert rows[0]["spend_cents"] == 20000
    assert rows[0]["accrued_cents"] == 400
    assert rows[0]["yield_bps"] == 200
    assert rows[0]["claim_rate_bps"] == 0
    assert rows[0]["unclaimed_cents"] == 400


def test_digest_on_empty_database(db: Database) -> None:
    digest = sourcing_reports.sourcing_digest(db, "2027-06-30")
    assert digest["plans"] == {"total": 0, "unconverted_cents": 0}
    assert digest["rebates"]["unclaimed_cents"] == 0
    assert digest["consignment"]["held_value_cents"] == 0
    assert digest["vmi"]["active_agreements"] == 0
    assert digest["spares"]["profiled"] == 0


def test_plan_conversion_and_coverage_shapes(db: Database) -> None:
    assert sourcing_reports.plan_conversion(db) == []
    coverage = sourcing_reports.spares_coverage(db)
    assert coverage["unprofiled"] == 0
    assert coverage["by_criticality"] == {}
    bands = sourcing_reports.vmi_band_summary(db)
    assert bands["bands"]["below_min"]["agreements"] == 0
