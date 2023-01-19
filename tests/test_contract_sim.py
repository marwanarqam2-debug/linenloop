"""Contract profitability projection: exact monthly arithmetic."""

from __future__ import annotations

from dataclasses import replace
from fractions import Fraction

import pytest

from conftest import ACTOR
from linenloop.contract_sim import (
    ContractLineSim,
    ContractSimParams,
    contract_scenario_deltas,
    project_contract,
    simulate_contract_db,
)
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.items import add_item

LINE = ContractLineSim(
    item_code="SHT-Q",
    par_level=100,
    rental_cents=200,
    weight_grams=500,
    replacement_cents=2400,
)
COSTS = ContractSimParams(
    wash_cents_per_kg=100,
    transport_cents_per_drop=1000,
    loss_bps_monthly=100,
    labour_minutes_per_drop=30,
    labour_cents_per_hour=2000,
)


def test_monthly_projection_exact() -> None:
    # 3 deliveries/week = exactly 13 drops/month; half of par (50
    # pieces) exchanges per drop at 200c = 10000c revenue per drop.
    result = project_contract([LINE], 3, replace(COSTS, horizon_months=12))
    month = result["months"][0]
    assert month["drops_milli"] == 13000
    assert month["pieces_milli"] == 650000
    assert month["wash_grams"] == 325000
    assert month["revenue_cents"] == 130000
    assert month["wash_cents"] == 32500
    assert month["transport_cents"] == 13000
    assert month["loss_cents"] == 2400  # 1% of 100 x 2400c par value
    assert month["labour_cents"] == 13000
    assert month["total_cost_cents"] == 60900
    assert month["profit_cents"] == 69100
    assert month["margin_bps"] == 5315
    assert result["total_revenue_cents"] == 130000 * 12
    assert result["total_profit_cents"] == 69100 * 12
    assert result["margin_bps"] == 5315
    assert result["par_pieces"] == 100
    assert result["par_replacement_cents"] == 240000
    assert result["npv_cents"] == 69100 * 12  # no discount, no upfront
    assert result["payback_month"] == 0


def test_escalation_and_growth_step_annually() -> None:
    result = project_contract(
        [LINE],
        3,
        replace(
            COSTS, horizon_months=25, price_escalation_bps_year=1000, volume_growth_bps_year=1000
        ),
    )
    months = result["months"]
    assert months[11]["revenue_cents"] == 130000  # month 12: base year
    # Month 13: price x1.1 and volume x1.1.
    assert months[12]["revenue_cents"] == 157300
    assert months[12]["drops_milli"] == 14300
    # Month 25: both factors squared (1.21 each).
    assert months[24]["revenue_cents"] == round(130000 * 1.21 * 1.21)
    # Loss grows with volume only, not with price escalation.
    assert months[12]["loss_cents"] == 2640
    assert months[24]["loss_cents"] == round(2400 * 1.21)


def test_npv_discounting_and_payback() -> None:
    result = project_contract(
        [LINE], 3, replace(COSTS, horizon_months=2, discount_bps_monthly=100, upfront_cents=100000)
    )
    expected = (
        Fraction(-100000)
        + Fraction(69100) / Fraction(101, 100)
        + Fraction(69100) / Fraction(101, 100) ** 2
    )
    assert result["npv_cents"] == round(expected)
    assert result["months"][0]["discounted_profit_cents"] == 68416
    # Cumulative profit passes the 100000c upfront in month 2.
    assert result["payback_month"] == 2
    never = project_contract([LINE], 3, replace(COSTS, horizon_months=3, upfront_cents=10**9))
    assert never["payback_month"] is None
    assert never["npv_cents"] < 0


def test_scenario_deltas_price_loss_volume() -> None:
    result = contract_scenario_deltas(
        [LINE], 3, price_change_bps=1000, params=replace(COSTS, horizon_months=12)
    )
    # +10% rental: +13000c revenue/month, costs unchanged.
    assert result["deltas"]["total_revenue_cents"] == 13000 * 12
    assert result["deltas"]["total_profit_cents"] == 13000 * 12
    assert result["deltas"]["total_cost_cents"] == 0

    loss = contract_scenario_deltas(
        [LINE], 3, loss_change_bps=100, params=replace(COSTS, horizon_months=12)
    )
    # +100bps monthly loss on 240000c par value = +2400c/month cost.
    assert loss["deltas"]["total_cost_cents"] == 2400 * 12
    assert loss["deltas"]["total_profit_cents"] == -2400 * 12

    volume = contract_scenario_deltas(
        [LINE], 3, volume_change_bps=10000, params=replace(COSTS, horizon_months=1)
    )
    # Double par doubles revenue and wash/loss, but drops (transport
    # and labour per drop) stay put.
    assert volume["variant"]["total_revenue_cents"] == 260000
    assert volume["deltas"]["total_profit_cents"] == 130000 - 32500 - 2400

    with pytest.raises(ValidationError):
        contract_scenario_deltas([LINE], 3, loss_change_bps=-200, params=COSTS)


def test_validation_is_loud() -> None:
    with pytest.raises(ValidationError):
        project_contract([], 3)
    with pytest.raises(ValidationError):
        project_contract([LINE], 0)
    with pytest.raises(ValidationError):
        project_contract([LINE], 8)
    with pytest.raises(ValidationError):
        project_contract([LINE, LINE], 3)
    with pytest.raises(ValidationError):
        project_contract([ContractLineSim("X-1", 0, 100, 100, 100)], 3)
    with pytest.raises(ValidationError):
        project_contract([LINE], 3, ContractSimParams(horizon_months=121))
    with pytest.raises(ValidationError):
        project_contract([LINE], 3, ContractSimParams(exchange_bps=0))


def test_simulate_contract_db_reads_lines_and_weekdays(db: Database) -> None:
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 200, 2400, weight_grams=500)
    add_contract(db, ACTOR, "C-1", "HTL-01", "2027-01-01", delivery_weekdays="mon,wed,fri")
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 100)
    set_contract_status(db, ACTOR, "C-1", "active")
    result = simulate_contract_db(db, "C-1", replace(COSTS, horizon_months=12))
    assert result["contract_code"] == "C-1"
    assert result["customer_code"] == "HTL-01"
    assert result["deliveries_per_week"] == 3
    assert result["total_profit_cents"] == 69100 * 12
    assert result["lines"][0]["par_level"] == 100

    add_contract(db, ACTOR, "C-2", "HTL-01", "2027-01-01")
    with pytest.raises(ValidationError):
        simulate_contract_db(db, "C-2")
