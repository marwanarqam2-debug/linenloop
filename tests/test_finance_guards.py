"""Finance guard paths: supplier journals, budgets, assets, periods."""

from __future__ import annotations

import pytest

from conftest import (
    ACTOR,
    make_chemco,
    run_delivery,
    seed_chart_of_accounts,
    seed_contract_stock,
    sent_chemco_order,
)
from linenloop import (
    assets,
    budgets,
    cashflow,
    gl,
    journal_sources,
    periods,
    receipts,
    supplier_invoices,
)
from linenloop.billing import generate_invoice
from linenloop.db import Database
from linenloop.deposits import receive_deposit
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.inventory import receive_stock
from linenloop.invoice_lifecycle import issue_invoice
from linenloop.receivables import issue_credit_note


@pytest.fixture()
def chart(db: Database) -> None:
    seed_chart_of_accounts(db)


def test_supplier_and_credit_note_journals(db: Database, chart: None) -> None:
    make_chemco(db)
    sent_chemco_order(db)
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
    with pytest.raises(StateError, match="only approved"):
        journal_sources.journal_supplier_invoice(db, ACTOR, "SINV-1")
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")
    supplier_invoices.approve_supplier_invoice(db, "pat", "SINV-1")
    entry = journal_sources.journal_supplier_invoice(db, ACTOR, "SINV-1", "CC-NORTH")
    assert entry["total_cents"] == 21000
    purchases = [line for line in entry["lines"] if line["account_code"] == "5000"]
    assert purchases[0]["debit_cents"] == 20000
    assert purchases[0]["cost_centre_code"] == "CC-NORTH"
    supplier_invoices.pay_supplier_invoice(db, ACTOR, "SPAY-1", "SINV-1", 21000, "2027-01-20")
    payment_entry = journal_sources.journal_supplier_payment(db, ACTOR, "SPAY-1")
    assert payment_entry["balanced"]
    seed_contract_stock(db)
    receive_stock(db, ACTOR, "SHT-Q", 50, plant_code="NORTH")
    run_delivery(db, lines=(("deliver", 10),))
    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-02-01", "2027-02-28")
    issue_invoice(db, ACTOR, "INV-1", "2027-02-05")
    issue_credit_note(db, ACTOR, "CN-1", "INV-1", 500, "short delivery")
    note_entry = journal_sources.journal_credit_note(db, ACTOR, "CN-1")
    assert note_entry["total_cents"] == 500


def test_gl_listing_and_draft_delete(db: Database, chart: None) -> None:
    assert gl.list_accounts(db, kind="asset")
    assert gl.list_cost_centres(db, "NORTH")[0]["code"] == "CC-NORTH"
    gl.create_entry(
        db, ACTOR, "JE-D", "2027-02-01", [("5100", 100, 0, "", ""), ("1000", 0, 100, "", "")]
    )
    assert gl.list_entries(db, status="draft")[0]["code"] == "JE-D"
    assert gl.delete_draft(db, ACTOR, "JE-D")["deleted"] is True
    assert gl.list_entries(db) == []
    with pytest.raises(ValidationError, match="at least two"):
        gl.create_entry(db, ACTOR, "JE-X", "2027-02-01", [("5100", 100, 0, "", "")])
    with pytest.raises(ConflictError, match="already journalled"):
        gl.create_entry(
            db,
            ACTOR,
            "JE-A",
            "2027-02-01",
            [("5100", 100, 0, "", ""), ("1000", 0, 100, "", "")],
            source_kind="manual",
            source_code="SRC-1",
        )
        gl.create_entry(
            db,
            ACTOR,
            "JE-B",
            "2027-02-01",
            [("5100", 100, 0, "", ""), ("1000", 0, 100, "", "")],
            source_kind="manual",
            source_code="SRC-1",
        )


def test_budget_unbudgeted_and_archive(db: Database, chart: None) -> None:
    budgets.create_budget(db, ACTOR, "B-1", "Feb", "2027-02-01", "2027-02-28")
    with pytest.raises(StateError, match="no lines"):
        budgets.approve_budget(db, ACTOR, "B-1")
    budgets.set_budget_line(db, ACTOR, "B-1", "CC-NORTH", "revenue", 1000)
    budgets.approve_budget(db, ACTOR, "B-1")
    gl.create_entry(
        db,
        ACTOR,
        "JE-U",
        "2027-02-10",
        [("5100", 3000, 0, "CC-NORTH", "NORTH"), ("1000", 0, 3000, "", "")],
    )
    gl.post_entry(db, ACTOR, "JE-U")
    report = budgets.budget_vs_actual(db, "B-1")
    unbudgeted = [line for line in report["lines"] if line.get("unbudgeted")]
    assert unbudgeted[0]["category"] == "expense"
    assert unbudgeted[0]["favourable"] is False
    assert budgets.list_budgets(db, status="approved")[0]["code"] == "B-1"
    assert budgets.archive_budget(db, ACTOR, "B-1")["status"] == "archived"
    with pytest.raises(StateError, match="already archived"):
        budgets.archive_budget(db, ACTOR, "B-1")


def test_asset_guards_and_full_depreciation(db: Database, chart: None) -> None:
    with pytest.raises(ValidationError, match="residual"):
        assets.register_asset(
            db, ACTOR, "FA-X", "X", "other", "2027-01-01", 1000, 12, residual_cents=1000
        )
    with pytest.raises(ValidationError, match="must name its machine"):
        assets.register_asset(db, ACTOR, "FA-X", "X", "machine", "2027-01-01", 1000, 12)
    assets.register_asset(
        db, ACTOR, "FA-S", "Small", "other", "2027-01-01", 1200, 2, plant_code="NORTH"
    )
    assets.run_depreciation(db, ACTOR, "2027-01")
    assets.run_depreciation(db, ACTOR, "2027-02")
    third = assets.run_depreciation(db, ACTOR, "2027-03")
    assert third["charged"] == []
    summary = assets.asset_register_summary(db, "2027-03-31")
    assert summary["fully_depreciated"] == ["FA-S"]
    assert assets.list_assets(db, kind="other", status="active")
    with pytest.raises(ValidationError, match="precede"):
        assets.dispose_asset(db, ACTOR, "FA-S", "2026-12-01", 0)


def test_cashflow_payables_deposits_negative(db: Database, chart: None) -> None:
    seed_contract_stock(db)
    receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 9000, "2027-02-01")
    make_chemco(db)
    sent_chemco_order(db)
    receipts.record_receipt(db, ACTOR, "GR-1", "PO-1", {"ALK-25L": 4}, "2027-02-02")
    supplier_invoices.record_supplier_invoice(
        db,
        ACTOR,
        "SINV-1",
        "CHEMCO",
        "INV-900",
        "2027-02-03",
        {"ALK-25L": (4, 5000)},
        purchase_order_code="PO-1",
    )
    supplier_invoices.match_supplier_invoice(db, ACTOR, "SINV-1")
    supplier_invoices.approve_supplier_invoice(db, "pat", "SINV-1")
    run = cashflow.run_forecast(db, ACTOR, "CF-N", "2027-02-08", 6, 1000, include_deposits=True)
    assert run["negative_weeks"]
    assert cashflow.list_forecasts(db)[0]["code"] == "CF-N"
    compare = cashflow.forecast_vs_actual(db, "CF-N", "2027-02-10")
    assert any(week["pending"] for week in compare["weeks"])


def test_period_items_and_listing(db: Database, chart: None) -> None:
    periods.create_period(db, ACTOR, "2027-03")
    periods.add_checklist_item(db, ACTOR, "2027-03", "audit_pack", "Audit pack", required=True)
    with pytest.raises(ConflictError, match="already exists"):
        periods.add_checklist_item(db, ACTOR, "2027-03", "audit_pack", "Again")
    periods.complete_checklist_item(db, ACTOR, "2027-03", "audit_pack", "filed")
    with pytest.raises(StateError, match="already signed off"):
        periods.complete_checklist_item(db, ACTOR, "2027-03", "audit_pack")
    with pytest.raises(ValidationError, match="no checklist item"):
        periods.complete_checklist_item(db, ACTOR, "2027-03", "nope")
    assert periods.list_periods(db, status="open")[0]["code"] == "2027-03"
    assert periods.period_code_for(periods.period_bounds("2027-03")[0]) == "2027-03"
    with pytest.raises(StateError, match="already open"):
        periods.reopen_period(db, ACTOR, "2027-03", "why")
    with pytest.raises(StateError, match="must be closed"):
        periods.lock_period(db, ACTOR, "2027-03")
