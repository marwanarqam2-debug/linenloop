"""KPI dashboard sections, comparison and snapshots."""

from __future__ import annotations

from conftest import ACTOR, make_customer
from linenloop import billing, kpi
from linenloop.db import Database


def test_dashboard_and_snapshot(db: Database) -> None:
    make_customer(db)
    billing.generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-01-01", "2027-01-31")
    billing.add_invoice_line(db, ACTOR, "INV-1", "Rental", 1, 80000)
    billing.issue_invoice(db, ACTOR, "INV-1", "2027-02-01")
    billing.record_payment(db, ACTOR, "INV-1", 80000, "bank_transfer", "2027-02-15")
    board = kpi.dashboard(db, "2027-02-01", "2027-02-28")
    assert board["financial"]["invoiced_cents"] == 80000
    assert board["financial"]["collection_percent"] == 100.0
    assert board["operational"]["delivery_completion_percent"] is None
    assert board["quality"]["first_pass_yield_percent"] is None
    snapshot = kpi.snapshot_kpi(db, ACTOR, "KPI-2027-02", "2027-02-01", "2027-02-28")
    assert snapshot["metrics"]["financial"]["collected_cents"] == 80000
    assert kpi.list_snapshots(db)[0]["code"] == "KPI-2027-02"
    comparison = kpi.compare(db, "2027-02-01", "2027-02-28", "2027-01-01", "2027-01-31")
    assert comparison["deltas"]["financial"]["invoiced_cents"] == 80000
