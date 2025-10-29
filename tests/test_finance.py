"""GL, journal generation, budgets, assets, cashflow and periods."""

from __future__ import annotations

import pytest

from conftest import (
    ACTOR,
    make_machine,
    run_delivery,
    seed_chart_of_accounts,
    seed_contract_stock,
)
from linenloop import asset_disposal, assets, budgets, cashflow, gl, journal_sources, periods
from linenloop.billing import generate_invoice
from linenloop.db import Database
from linenloop.deposits import receive_deposit
from linenloop.errors import ConflictError, StateError, ValidationError
from linenloop.invoice_lifecycle import issue_invoice
from linenloop.receivables import record_customer_payment


@pytest.fixture()
def chart(db: Database) -> None:
    seed_chart_of_accounts(db)


def issued_invoice(db: Database, tax_bps: int = 1000) -> None:
    seed_contract_stock(db)
    from linenloop.inventory import receive_stock

    receive_stock(db, ACTOR, "SHT-Q", 50, plant_code="NORTH")
    run_delivery(db, lines=(("deliver", 10),))
    generate_invoice(db, ACTOR, "INV-1", "HTL-01", "2027-02-01", "2027-02-28", tax_bps)
    issue_invoice(db, ACTOR, "INV-1", "2027-02-05")


def test_account_and_mapping_guards(db: Database, chart: None) -> None:
    with pytest.raises(ConflictError):
        gl.add_account(db, ACTOR, "1000", "Duplicate", "asset")
    with pytest.raises(ValidationError):
        gl.add_account(db, ACTOR, "9000", "Bad", "banana")
    with pytest.raises(ValidationError):
        gl.set_mapping(db, ACTOR, "not_a_role", "1000")
    with pytest.raises(StateError, match="mapped"):
        gl.retire_account(db, ACTOR, "1000")
    gl.add_account(db, ACTOR, "9000", "Suspense", "asset")
    assert gl.retire_account(db, ACTOR, "9000")["status"] == "retired"
    with pytest.raises(StateError, match="retired"):
        gl.set_mapping(db, ACTOR, "cash", "9000")
    mappings = {row["role"]: row["account_code"] for row in gl.list_mappings(db)}
    assert mappings["cash"] == "1000"
    assert set(mappings) == set(gl.ROLES)


def test_manual_entry_balancing_and_posting(db: Database, chart: None) -> None:
    with pytest.raises(ValidationError, match="does not balance"):
        gl.create_entry(
            db,
            ACTOR,
            "JE-1",
            "2027-02-01",
            [("5100", 500, 0, "CC-NORTH", "NORTH"), ("1000", 0, 400, "", "")],
        )
    with pytest.raises(ValidationError, match="debit or a credit"):
        gl.create_entry(
            db, ACTOR, "JE-1", "2027-02-01", [("5100", 500, 500, "", ""), ("1000", 0, 500, "", "")]
        )
    entry = gl.create_entry(
        db,
        ACTOR,
        "JE-1",
        "2027-02-01",
        [("5100", 500, 0, "CC-NORTH", "NORTH"), ("1000", 0, 500, "", "")],
        memo="accrual",
    )
    assert entry["balanced"] and entry["total_cents"] == 500
    assert gl.post_entry(db, ACTOR, "JE-1")["status"] == "posted"
    with pytest.raises(StateError, match="not draft"):
        gl.post_entry(db, ACTOR, "JE-1")
    with pytest.raises(StateError, match="only draft"):
        gl.delete_draft(db, ACTOR, "JE-1")
    balance = {row["code"]: row for row in gl.trial_balance(db, "2027-02-28")}
    assert balance["5100"]["balance_cents"] == 500
    assert balance["1000"]["balance_cents"] == -500
    ledger = gl.account_ledger(db, "5100", "2027-02-01", "2027-02-28")
    assert [row["entry_code"] for row in ledger] == ["JE-1"]


def test_entry_reversal(db: Database, chart: None) -> None:
    gl.create_entry(
        db, ACTOR, "JE-1", "2027-02-01", [("5100", 700, 0, "", ""), ("1000", 0, 700, "", "")]
    )
    gl.post_entry(db, ACTOR, "JE-1")
    reversal = gl.reverse_entry(db, ACTOR, "JE-1", "JE-1R", "2027-02-02", "wrong amount")
    assert reversal["status"] == "posted"
    assert gl.get_entry(db, "JE-1")["status"] == "reversed"
    balance = {row["code"]: row for row in gl.trial_balance(db, "2027-02-28")}
    assert balance["5100"]["balance_cents"] == 0
    with pytest.raises(StateError, match="only posted"):
        gl.reverse_entry(db, ACTOR, "JE-1", "JE-1R2", "2027-02-03", "again")


def test_journal_generation_from_operations(db: Database, chart: None) -> None:
    issued_invoice(db)
    record_customer_payment(db, ACTOR, "PAY-1", "HTL-01", 1000, "bank_transfer", "2027-02-10")
    receive_deposit(db, ACTOR, "DEP-1", "HTL-01", 5000, "2027-02-03")
    result = journal_sources.generate_journals(db, ACTOR, "2027-02-01", "2027-02-28")
    assert sorted(result["created"]) == ["JE-DEP-DEP-1", "JE-INV-INV-1", "JE-PAY-PAY-1"]
    invoice_entry = gl.get_entry(db, "JE-INV-INV-1")
    assert invoice_entry["balanced"]
    # 10 pieces at 185c = 1850 subtotal, 10% tax = 185, total 2035.
    assert invoice_entry["total_cents"] == 2035
    again = journal_sources.generate_journals(db, ACTOR, "2027-02-01", "2027-02-28")
    assert again["created"] == []
    assert len(again["skipped"]) == 3
    posted = journal_sources.post_drafts(db, ACTOR, "2027-02-01", "2027-02-28")
    assert len(posted["posted"]) == 3 and posted["refused"] == []
    export = gl.export_journal(db, "2027-02-01", "2027-02-28")
    assert export["balanced"] and export["debit_cents"] == export["credit_cents"]
    csv_text = gl.export_journal_csv(db, "2027-02-01", "2027-02-28")
    assert csv_text.splitlines()[0].startswith("entry_date,entry_code")
    assert "JE-INV-INV-1" in csv_text


def test_budget_vs_actual(db: Database, chart: None) -> None:
    budgets.create_budget(db, ACTOR, "B-2027-02", "February", "2027-02-01", "2027-02-28")
    budgets.set_budget_line(db, ACTOR, "B-2027-02", "CC-NORTH", "expense", 10000)
    budgets.set_budget_line(db, ACTOR, "B-2027-02", "CC-NORTH", "revenue", 50000)
    budgets.approve_budget(db, ACTOR, "B-2027-02")
    with pytest.raises(StateError, match="frozen"):
        budgets.set_budget_line(db, ACTOR, "B-2027-02", "CC-NORTH", "expense", 1)
    gl.create_entry(
        db,
        ACTOR,
        "JE-EXP",
        "2027-02-10",
        [("5100", 12000, 0, "CC-NORTH", "NORTH"), ("1000", 0, 12000, "", "")],
    )
    gl.post_entry(db, ACTOR, "JE-EXP")
    gl.create_entry(
        db,
        ACTOR,
        "JE-REV",
        "2027-02-11",
        [("1100", 60000, 0, "", ""), ("4000", 0, 60000, "CC-NORTH", "NORTH")],
    )
    gl.post_entry(db, ACTOR, "JE-REV")
    report = budgets.budget_vs_actual(db, "B-2027-02")
    lines = {line["category"]: line for line in report["lines"]}
    assert lines["expense"]["actual_cents"] == 12000
    assert lines["expense"]["variance_cents"] == 2000
    assert lines["expense"]["favourable"] is False
    assert lines["revenue"]["variance_cents"] == 10000
    assert lines["revenue"]["favourable"] is True
    by_plant = budgets.budget_by_plant(db, "B-2027-02")
    assert by_plant[0]["plant_code"] == "NORTH"
    assert by_plant[0]["actual_cents"] == 72000
    copied = budgets.copy_budget(db, ACTOR, "B-2027-02", "B-2027-03", "2027-03-01", "2027-03-31")
    assert copied["total_cents"] == 60000


def test_depreciation_straight_line_and_disposal(db: Database, chart: None) -> None:
    make_machine(db)
    asset = assets.register_asset(
        db,
        ACTOR,
        "FA-1",
        "Washer 1",
        "machine",
        "2027-01-15",
        120000,
        12,
        residual_cents=12000,
        machine_code="W-1",
        cost_centre_code="CC-NORTH",
    )
    assert asset["plant_code"] == "NORTH"
    with pytest.raises(ConflictError, match="already registered"):
        assets.register_asset(
            db, ACTOR, "FA-2", "Copy", "machine", "2027-01-15", 1000, 12, machine_code="W-1"
        )
    run = assets.run_depreciation(db, ACTOR, "2027-02")
    assert run["total_cents"] == 9000  # (120000-12000)/12
    assert run["journal_code"] == "JE-DEP-2027-02"
    again = assets.run_depreciation(db, ACTOR, "2027-02")
    assert again["charged"] == []
    schedule = assets.depreciation_schedule(db, "FA-1")
    assert schedule[0]["book_value_cents"] == 111000
    disposed = asset_disposal.dispose_asset(db, ACTOR, "FA-1", "2027-03-01", 100000)
    assert disposed["gain_cents"] == -11000
    assert disposed["status"] == "disposed"
    summary = asset_disposal.asset_register_summary(db, "2027-03-31")
    assert summary["total_cost_cents"] == 120000


def test_depreciation_declining_balance(db: Database, chart: None) -> None:
    assets.register_asset(
        db,
        ACTOR,
        "FA-9",
        "Van kit",
        "other",
        "2027-01-01",
        100000,
        10,
        method="declining_balance",
        plant_code="NORTH",
    )
    first = assets.run_depreciation(db, ACTOR, "2027-01")
    assert first["total_cents"] == 20000  # double-declining: 2/10 of book
    second = assets.run_depreciation(db, ACTOR, "2027-02")
    assert second["total_cents"] == 16000


def test_cashflow_forecast(db: Database, chart: None) -> None:
    issued_invoice(db)
    # Invoice due 2027-03-07 (30 day terms from 2027-02-05), total 2035.
    run = cashflow.run_forecast(db, ACTOR, "CF-1", "2027-02-08", 6, 10000)
    inflows = {line["week_start"]: line["inflow_cents"] for line in run["lines"]}
    assert sum(inflows.values()) == 2035
    assert run["lines"][-1]["closing_cents"] == 12035
    assert run["negative_weeks"] == []
    record_customer_payment(db, ACTOR, "PAY-9", "HTL-01", 2035, "bank_transfer", "2027-03-08")
    compare = cashflow.forecast_vs_actual(db, "CF-1", "2027-03-31")
    actual = sum(int(w["actual_inflow_cents"] or 0) for w in compare["weeks"])
    assert actual == 2035


def test_period_close_checklist_and_lock(db: Database, chart: None) -> None:
    periods.create_period(db, ACTOR, "2027-02")
    with pytest.raises(ValidationError):
        periods.create_period(db, ACTOR, "2027-13")
    with pytest.raises(StateError, match="outstanding"):
        periods.close_period(db, "pat", "2027-02")
    for item in periods.outstanding_items(db, "2027-02"):
        periods.complete_checklist_item(db, ACTOR, "2027-02", str(item["item_key"]))
    with pytest.raises(StateError, match="cannot close"):
        periods.close_period(db, ACTOR, "2027-02")  # second person required
    assert periods.close_period(db, "pat", "2027-02")["status"] == "closed"
    # Back-dated cash recording into the closed month is refused.
    seed_contract_stock(db)
    with pytest.raises(StateError, match="period 2027-02 is closed"):
        record_customer_payment(db, ACTOR, "PAY-LATE", "HTL-01", 100, "bank_transfer", "2027-02-20")
    reopened = periods.reopen_period(db, ACTOR, "2027-02", "late invoice found")
    assert reopened["status"] == "open"
    periods.close_period(db, "pat", "2027-02")
    assert periods.lock_period(db, ACTOR, "2027-02")["status"] == "locked"
    with pytest.raises(StateError, match="locked"):
        periods.reopen_period(db, ACTOR, "2027-02", "please")
    with pytest.raises(StateError, match="locked"):
        periods.require_open_for_date(db, "2027-02-15", "post a journal")
    periods.require_open_for_date(db, "2027-03-15", "post a journal")  # no period: fine
