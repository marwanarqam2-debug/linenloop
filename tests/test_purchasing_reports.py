"""Purchasing reports over a realistic order-receipt-invoice cycle."""

from __future__ import annotations

import pytest

from conftest import ACTOR, Cli, make_chemco, make_plant, sent_chemco_order
from linenloop import purchasing_reports, receipts, supplier_invoices, suppliers
from linenloop.db import Database


@pytest.fixture()
def cycle(db: Database) -> None:
    make_plant(db)
    make_chemco(db)
    sent_chemco_order(db, quantity=4)
    receipts.record_receipt(
        db,
        ACTOR,
        "GR-1",
        "PO-1",
        {"ALK-25L": 3},
        "2027-01-07",
        rejected={"ALK-25L": 1},
        rejection_reason="leaking",
    )
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-1",
        "2027-01-09",
        {"ALK-25L": (3, 5000)},
        purchase_order_code="PO-1",
    )


def test_spend_commitments_and_accuracy(db: Database, cycle: None) -> None:
    spend = purchasing_reports.supplier_spend(db, "2027-01-01", "2027-01-31")
    assert spend[0]["invoiced_cents"] == 15000
    commitments = purchasing_reports.open_commitments(db)
    assert commitments[0]["committed_cents"] == 5000  # one drum outstanding
    assert commitments[0]["outstanding_packs"] == 1
    accuracy = purchasing_reports.receipt_accuracy(db, "2027-01-01", "2027-01-31")
    assert accuracy[0]["rejection_percent"] == 25.0


def test_lead_time_and_price_drift(db: Database, cycle: None) -> None:
    performance = purchasing_reports.lead_time_performance(db)
    assert performance[0]["average_actual_days"] == 3.0
    assert performance[0]["on_time_percent"] == 100.0
    variance = purchasing_reports.price_variance(db)
    assert variance[0]["drift_percent"] == 0.0
    assert variance[0]["times_ordered"] == 1
    assert suppliers.list_suppliers(db)[0]["payable_cents"] == 15000


def test_purchasing_report_cli(cli: Cli) -> None:
    cli.ok(
        "purchasing-report", "spend", "--period-start", "2027-01-01", "--period-end", "2027-01-31"
    )
    cli.ok("purchasing-report", "price-variance")
    cli.ok("purchasing-report", "lead-time")
    cli.ok("purchasing-report", "commitments")
    cli.ok(
        "purchasing-report",
        "receipt-accuracy",
        "--period-start",
        "2027-01-01",
        "--period-end",
        "2027-01-31",
    )
