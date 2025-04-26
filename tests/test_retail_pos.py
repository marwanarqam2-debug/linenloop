"""Laundrette POS: machines, coin-op cycles, till reconciliation."""

from __future__ import annotations

import pytest

from linenloop import retail_pos, retail_stores, retail_tills
from linenloop.db import Database
from linenloop.errors import ConflictError, StateError, ValidationError
from retail_seed import ACTOR, TILL_EXPECTED_CENTS, open_till_with_sales, paid_order, seeded


def test_machine_price_must_be_whole_coins(db: Database) -> None:
    seeded(db)
    with pytest.raises(ValidationError, match="whole number of 25-cent coins"):
        retail_stores.add_machine(db, ACTOR, "W2", "NORTH", "washer", 9_000, 460, 30)
    machine = retail_stores.add_machine(
        db, ACTOR, "W2", "NORTH", "washer", 9_000, 500, 30, coin_value_cents=50
    )
    assert machine["cycle_price_cents"] == 500
    assert machine["coin_value_cents"] == 50


def test_cycle_sale_exact_coins_and_points(db: Database) -> None:
    open_till_with_sales(db)
    statement = retail_tills.till_statement(db, "TILL-1")
    assert statement["cash_cycle_sales_cents"] == 1_800
    assert statement["expected_cash_cents"] == 6_800  # card money stays out
    sale = retail_pos.record_cycle_sale(
        db, ACTOR, "W1", "TILL-1", 3, "cash", "2027-01-04", member_code="MIA"
    )
    assert sale["amount_cents"] == 1_350
    assert sale["coins"] == 54
    assert sale["points_earned"] == 13  # floor(1350 / 100) at bronze
    assert sale["expected_cash_cents"] == 8_150


def test_one_open_till_per_store_and_closed_till_refuses(db: Database) -> None:
    open_till_with_sales(db)
    with pytest.raises(ConflictError, match="already has open till"):
        retail_tills.open_till(db, ACTOR, "TILL-2", "NORTH", "2027-01-04", 0)
    retail_tills.close_till(db, ACTOR, "TILL-1", 6_800, "2027-01-04")
    with pytest.raises(StateError, match="closed"):
        retail_pos.record_cycle_sale(db, ACTOR, "W1", "TILL-1", 1, "cash", "2027-01-04")
    with pytest.raises(StateError, match="already closed"):
        retail_tills.close_till(db, ACTOR, "TILL-1", 6_800, "2027-01-04")


def test_till_reconciles_to_the_cent_with_movements(db: Database) -> None:
    paid_order(db)
    statement = retail_tills.till_statement(db, "TILL-1")
    assert statement["opening_float_cents"] == 5_000
    assert statement["cash_cycle_sales_cents"] == 1_800
    assert statement["cash_order_payments_cents"] == 1_488
    assert statement["expected_cash_cents"] == TILL_EXPECTED_CENTS
    retail_tills.till_movement(db, ACTOR, "TILL-1", "drop", 5_000, "2027-01-05", "DROP-1")
    retail_tills.till_movement(
        db, ACTOR, "TILL-1", "payout", 300, "2027-01-05", "PAY-1", "detergent"
    )
    retail_tills.till_movement(db, ACTOR, "TILL-1", "float_in", 12, "2027-01-05", "F-1")
    closed = retail_tills.close_till(db, ACTOR, "TILL-1", 3_000, "2027-01-05")
    assert closed["expected_cash_cents"] == 3_000
    assert closed["variance_cents"] == 0
    assert closed["reconciled"] is True
    assert closed["has_variance"] is False


def test_till_variance_needs_reason_and_stays_named(db: Database) -> None:
    open_till_with_sales(db)
    with pytest.raises(ValidationError, match="variance reason is required"):
        retail_tills.close_till(db, ACTOR, "TILL-1", 6_750, "2027-01-04")
    closed = retail_tills.close_till(
        db, ACTOR, "TILL-1", 6_750, "2027-01-04", "two quarters short at count"
    )
    assert closed["variance_cents"] == -50
    assert closed["has_variance"] is True
    assert closed["reconciled"] is False


def test_movement_cannot_exceed_expected_cash(db: Database) -> None:
    open_till_with_sales(db)
    with pytest.raises(ValidationError, match="exceeds the 6800 cents"):
        retail_tills.till_movement(db, ACTOR, "TILL-1", "drop", 6_801, "2027-01-04", "D-1")


def test_out_of_service_machine_cannot_sell_and_board_flags_it(db: Database) -> None:
    open_till_with_sales(db)
    retail_stores.set_machine_status(db, ACTOR, "D1", "out_of_service")
    with pytest.raises(StateError, match="out_of_service"):
        retail_pos.record_cycle_sale(db, ACTOR, "D1", "TILL-1", 1, "cash", "2027-01-04")
    board = retail_pos.machine_board(db, "NORTH", "2027-01-04")
    assert board["total_cycles"] == 6
    assert board["total_revenue_cents"] == 2_300
    assert board["total_cash_cents"] == 1_800
    assert board["has_problems"] is True
    rows = {row["code"]: row for row in board["machines"]}  # type: ignore[attr-defined]
    assert rows["W1"]["sold_minutes"] == 120
    assert rows["W1"]["utilisation_bps"] == 1_667  # 120 / 720, rounded once


def test_strict_int_boundaries(db: Database) -> None:
    seeded(db)
    with pytest.raises(ValidationError):
        retail_stores.add_store(db, ACTOR, "S2", "South", tax_bps=True)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        retail_tills.open_till(db, ACTOR, "T-1", "NORTH", "2027-01-04", 50.0)  # type: ignore[arg-type]
