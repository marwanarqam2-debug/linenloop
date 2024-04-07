"""Treasury: accounts, movements, transfers, positions, liquidity."""

from __future__ import annotations

import pytest

from finance2_seed import ACTOR, bank_account, issued_invoice
from linenloop import finance2_reports, treasury, treasury_liquidity, treasury_transfers
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError


def test_account_position_is_derived_from_movements(db: Database) -> None:
    bank_account(db, opening_cents=100000, minimum_cents=20000)
    treasury.record_movement(db, ACTOR, "OPS", "receipt", 25000, "2027-01-10", "INV-9")
    treasury.record_movement(db, ACTOR, "OPS", "fee", 1500, "2027-01-12", "bank fee")
    early = treasury.get_bank_account(db, "OPS", "2027-01-11")
    assert early["balance_cents"] == 125000
    later = treasury.get_bank_account(db, "OPS", "2027-01-31")
    assert later["balance_cents"] == 123500
    assert later["headroom_cents"] == 103500
    assert later["below_minimum"] is False
    kinds = [(m["kind"], m["amount_cents"]) for m in treasury.list_movements(db, "OPS")]
    assert kinds == [("receipt", 25000), ("fee", -1500)]


def test_account_refuses_full_number_and_float_money(db: Database) -> None:
    with pytest.raises(ValidationError, match="exactly four"):
        treasury.add_bank_account(
            db,
            ACTOR,
            "OPS",
            "Ops",
            "Bank",
            "12345678",
            "checking",
            "USD",
            0,
            0,
            0,
            "2027-01-01",
        )
    with pytest.raises(ValidationError, match="integer cents"):
        treasury.add_bank_account(
            db,
            ACTOR,
            "OPS",
            "Ops",
            "Bank",
            "1234",
            "checking",
            "USD",
            100.0,
            0,
            0,
            "2027-01-01",  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="three-letter"):
        bank_account(db, currency_code="usd")


def test_movement_sign_rules_and_overdraft_floor(db: Database) -> None:
    bank_account(db, opening_cents=1000, overdraft_cents=500)
    with pytest.raises(ValidationError, match="kind carries the sign"):
        treasury.record_movement(db, ACTOR, "OPS", "payment", -100, "2027-01-05", "x")
    with pytest.raises(ConflictError, match="overdraft floor"):
        treasury.record_movement(db, ACTOR, "OPS", "payment", 1501, "2027-01-05", "x")
    result = treasury.record_movement(db, ACTOR, "OPS", "payment", 1500, "2027-01-05", "x")
    assert result["balance_cents"] == -500
    # A back-dated payment that breaches a later day is also refused.
    treasury.record_movement(db, ACTOR, "OPS", "receipt", 2000, "2027-01-20", "y")
    with pytest.raises(ConflictError, match="overdraft floor"):
        treasury.record_movement(db, ACTOR, "OPS", "payment", 100, "2027-01-06", "z")
    adjustment = treasury.record_movement(
        db, ACTOR, "OPS", "adjustment", -250, "2027-01-21", "correction"
    )
    assert adjustment["amount_cents"] == -250
    assert adjustment["balance_cents"] == 1250


def test_frozen_and_closed_accounts_refuse_movements(db: Database) -> None:
    bank_account(db, opening_cents=0)
    treasury.set_bank_account_status(db, ACTOR, "OPS", "frozen", "2027-01-05")
    with pytest.raises(StateError, match="frozen"):
        treasury.record_movement(db, ACTOR, "OPS", "receipt", 100, "2027-01-06", "x")
    treasury.set_bank_account_status(db, ACTOR, "OPS", "active", "2027-01-07")
    treasury.record_movement(db, ACTOR, "OPS", "receipt", 100, "2027-01-08", "x")
    with pytest.raises(ConflictError, match="still holds 100"):
        treasury.set_bank_account_status(db, ACTOR, "OPS", "closed", "2027-01-09")
    treasury.record_movement(db, ACTOR, "OPS", "payment", 100, "2027-01-09", "sweep")
    closed = treasury.set_bank_account_status(db, ACTOR, "OPS", "closed", "2027-01-10")
    assert closed["status"] == "closed"
    assert closed["closed_on"] == "2027-01-10"
    with pytest.raises(StateError, match="cannot move"):
        treasury.set_bank_account_status(db, ACTOR, "OPS", "active", "2027-01-11")


def test_cash_position_keeps_currencies_apart(db: Database) -> None:
    bank_account(db, "OPS", 100000, minimum_cents=150000)
    bank_account(db, "SAVE", 50000)
    bank_account(db, "EUR-ACC", 70000, currency_code="EUR")
    position = treasury.cash_position(db, "2027-01-31")
    assert position["totals_by_currency_cents"] == {"EUR": 70000, "USD": 150000}
    assert position["below_minimum"] == ["OPS"]
    concentration = finance2_reports.account_concentration(db, "2027-01-31")
    assert concentration["total_usd_cents"] == 150000
    assert concentration["largest_share_bps"] == 6666
    assert concentration["accounts"][0]["account_code"] == "OPS"


def test_transfer_executes_as_a_pair_and_reverses(db: Database) -> None:
    bank_account(db, "OPS", 100000)
    bank_account(db, "SAVE", 0)
    transfer = treasury_transfers.create_transfer(
        db, ACTOR, "TR-1", "OPS", "SAVE", 30000, "2027-01-10", "sweep"
    )
    assert transfer["status"] == "pending"
    assert treasury.get_bank_account(db, "OPS", "2027-01-31")["balance_cents"] == 100000
    with pytest.raises(ValidationError, match="before the value date"):
        treasury_transfers.execute_transfer(db, ACTOR, "TR-1", "2027-01-09")
    executed = treasury_transfers.execute_transfer(db, ACTOR, "TR-1", "2027-01-10")
    assert executed["status"] == "executed"
    assert [(m["account_code"], m["amount_cents"]) for m in executed["movements"]] == [
        ("OPS", -30000),
        ("SAVE", 30000),
    ]
    assert treasury.get_bank_account(db, "SAVE", "2027-01-31")["balance_cents"] == 30000
    reversed_ = treasury_transfers.reverse_transfer(
        db, ACTOR, "TR-1", "2027-01-15", "wrong account"
    )
    assert reversed_["status"] == "reversed"
    assert len(reversed_["movements"]) == 4
    assert treasury.get_bank_account(db, "OPS", "2027-01-31")["balance_cents"] == 100000
    assert treasury.get_bank_account(db, "SAVE", "2027-01-31")["balance_cents"] == 0
    with pytest.raises(StateError, match="not executed"):
        treasury_transfers.reverse_transfer(db, ACTOR, "TR-1", "2027-01-16", "again")


def test_transfer_refusals(db: Database) -> None:
    bank_account(db, "OPS", 1000)
    bank_account(db, "EUR-ACC", 0, currency_code="EUR")
    bank_account(db, "SAVE", 0)
    with pytest.raises(ValidationError, match="two different"):
        treasury_transfers.create_transfer(db, ACTOR, "TR-X", "OPS", "OPS", 100, "2027-01-10", "x")
    with pytest.raises(ConflictError, match="does not convert"):
        treasury_transfers.create_transfer(
            db, ACTOR, "TR-Y", "OPS", "EUR-ACC", 100, "2027-01-10", "x"
        )
    treasury_transfers.create_transfer(db, ACTOR, "TR-2", "OPS", "SAVE", 5000, "2027-01-10", "x")
    with pytest.raises(ConflictError, match="overdraft floor"):
        treasury_transfers.execute_transfer(db, ACTOR, "TR-2", "2027-01-10")
    cancelled = treasury_transfers.cancel_transfer(db, ACTOR, "TR-2", "no longer needed")
    assert cancelled["status"] == "cancelled"
    assert treasury_transfers.list_transfers(db, status="cancelled")[0]["code"] == "TR-2"


def test_liquidity_opens_from_real_cash(db: Database) -> None:
    issued_invoice(db)  # 1850 due 2027-03-03
    bank_account(db, "OPS", 100000)
    bank_account(db, "EUR-ACC", 70000, currency_code="EUR")
    bank_account(db, "SAVE", 0)
    treasury_transfers.create_transfer(
        db, ACTOR, "TR-1", "OPS", "SAVE", 40000, "2027-03-05", "sweep"
    )
    forecast = treasury_liquidity.liquidity_forecast(db, "2027-03-01", 2, 102000)
    assert forecast["opening_usd_cents"] == 100000
    assert forecast["non_usd_totals_cents"] == {"EUR": 70000}
    assert forecast["weeks"][0]["week_start"] == "2027-03-01"
    assert forecast["weeks"][0]["inflow_cents"] == 1850
    assert forecast["weeks"][0]["closing_cents"] == 101850
    assert forecast["weeks"][0]["below_reserve"] is True
    assert forecast["shortfall_cents"] == 150
    assert forecast["weeks_below_reserve"] == ["2027-03-01", "2027-03-08"]
    assert [t["code"] for t in forecast["pending_transfers"]] == ["TR-1"]


def test_movement_summary_and_dormancy(db: Database) -> None:
    bank_account(db, "OPS", 10000)
    bank_account(db, "SAVE", 5000)
    treasury.record_movement(db, ACTOR, "OPS", "receipt", 2000, "2027-01-10", "a")
    treasury.record_movement(db, ACTOR, "OPS", "fee", 300, "2027-01-11", "b")
    summary = finance2_reports.movement_summary(db, "OPS", "2027-01-01", "2027-01-31")
    assert summary["opening_cents"] == 10000
    assert summary["by_kind"]["receipt"] == {"count": 1, "amount_cents": 2000}
    assert summary["closing_cents"] == 11700
    assert summary["reconciles"] is True
    dormant = finance2_reports.dormant_accounts(db, "2027-06-01", 90)
    assert [a["account_code"] for a in dormant["accounts"]] == ["SAVE", "OPS"]
    assert dormant["accounts"][0]["last_movement_on"] is None
