"""Sourcing maths: exact values plus seeded property checks."""

from __future__ import annotations

import random

import pytest

from linenloop.errors import ConflictError, ValidationError
from linenloop.sourcing_math import (
    RebateTier,
    band_cost,
    days_until,
    matrix_policy,
    min_max,
    normal_loss,
    plan_quantity,
    rebate_for_spend,
    reorder_point,
    safety_stock,
    validate_tiers,
    vmi_score,
)

TIERS = [RebateTier(100000, 200), RebateTier(500000, 350)]


def test_safety_stock_exact() -> None:
    assert safety_stock(300, 4, 95) == 987  # ceil(1.645 * 300 * 2)
    assert safety_stock(0, 30, 99) == 0
    assert safety_stock(10, 0, 95) == 0
    with pytest.raises(ValidationError):
        safety_stock(10, 5, 100)


def test_reorder_point_exact() -> None:
    assert reorder_point(100, 300, 4, 95) == 1387  # ceil(400 + 987)
    assert reorder_point(0, 0, 7, 95) == 0


def test_plan_quantity_exact() -> None:
    plan = plan_quantity(100, 300, 4, 6, 500, 0, 500, 1, 95)
    assert plan.need_quantity == 1487  # ceil(100*10) + 987 - 500
    assert plan.packs == 3
    assert plan.order_quantity == 1500
    assert plan.safety_stock == 987
    assert plan.reorder_point == 1387


def test_plan_quantity_net_of_on_order_and_minimum() -> None:
    plan = plan_quantity(10, 0, 2, 8, 0, 95, 10, 3, 95)
    assert plan.need_quantity == 5  # target 100 - 95 on order
    assert plan.packs == 3  # supplier minimum beats ceil(5/10)
    assert plan_quantity(10, 0, 2, 8, 500, 0, 10, 3, 95).packs == 0


def test_days_until() -> None:
    assert days_until(10, 100, 20) == 8
    assert days_until(10, 20, 20) == 0
    assert days_until(0, 100, 20) == -1


def test_rebate_tiers_exact() -> None:
    assert rebate_for_spend(TIERS, 99999) == (0, 0)
    assert rebate_for_spend(TIERS, 250000) == (200, 5000)
    assert rebate_for_spend(TIERS, 500000) == (350, 17500)
    assert rebate_for_spend([], 500000) == (0, 0)


def test_tier_ladder_validation() -> None:
    with pytest.raises(ConflictError):
        validate_tiers([RebateTier(100, 300), RebateTier(200, 200)])
    with pytest.raises(ConflictError):
        validate_tiers([RebateTier(100, 200), RebateTier(100, 300)])


def test_min_max_exact() -> None:
    band = min_max(2, 1, 9, 30, 95)
    assert band.min_quantity == 23  # ceil(18 + 1.645*3)
    assert band.max_quantity == 83  # + 30 days at 2/day
    assert band.safety_stock == 5
    assert band.lead_time_demand == 18
    assert min_max(0, 0, 9, 30, 95).max_quantity == 0


def test_normal_loss_values() -> None:
    assert round(normal_loss(0), 6) == 0.398942
    assert round(normal_loss(1.645), 6) == 0.020886
    assert normal_loss(3) < normal_loss(2) < normal_loss(1) < normal_loss(0)
    assert normal_loss(-2) > 2  # deep shortage: loss approaches -z


def test_band_cost_exact() -> None:
    cost = band_cost(2, 1, 9, 23, 83, 1000, 2000, 5000)
    assert cost.holding_cents_per_year == 10600  # avg 53 * 1000c * 20%
    assert cost.stockout_cents_per_year == 3618
    assert cost.total_cents_per_year == 14218
    assert cost.expected_shortage_per_cycle_milli == 59
    with pytest.raises(ConflictError):
        band_cost(2, 1, 9, 83, 23, 1000, 2000, 5000)


def test_matrix_policy_cells() -> None:
    assert matrix_policy("C", "V")["service_level_percent"] == 99
    assert matrix_policy("A", "D")["service_level_percent"] == 90
    assert matrix_policy("b", "e")["cell"] == "BE"
    with pytest.raises(ValidationError):
        matrix_policy("A", "X")


def test_vmi_score_exact() -> None:
    assert vmi_score(30, 10, 50, 0, 0) == 10000
    assert vmi_score(5, 10, 50, 4, 1) == 6750  # -3000 band, -250 rejections
    assert vmi_score(90, 10, 50, 0, 0) == 7000  # overfill penalty capped
    assert vmi_score(0, 10, 50, 2, 2) == 3000


def test_property_safety_stock_monotonic() -> None:
    rng = random.Random(20261224)
    for _ in range(200):
        stddev = rng.uniform(0, 500)
        lead = rng.randint(0, 60)
        assert safety_stock(stddev, lead, 99) >= safety_stock(stddev, lead, 90)
        assert safety_stock(stddev * 2, lead, 95) >= safety_stock(stddev, lead, 95)
        assert safety_stock(stddev, lead + 5, 95) >= safety_stock(stddev, lead, 95)


def test_property_plan_covers_need() -> None:
    rng = random.Random(7)
    for _ in range(200):
        mean, stddev = rng.uniform(0, 200), rng.uniform(0, 200)
        lead, horizon = rng.randint(0, 30), rng.randint(1, 90)
        on_hand, on_order = rng.randint(0, 5000), rng.randint(0, 5000)
        pack, minimum = rng.randint(1, 1000), rng.randint(1, 10)
        plan = plan_quantity(mean, stddev, lead, horizon, on_hand, on_order, pack, minimum, 95)
        if plan.need_quantity:
            assert plan.order_quantity >= plan.need_quantity
            assert plan.packs >= minimum
        else:
            assert plan.packs == 0
        assert plan.reorder_point >= plan.safety_stock


def test_property_rebate_monotonic_in_spend() -> None:
    rng = random.Random(11)
    spends = sorted(rng.randint(0, 2000000) for _ in range(200))
    rebates = [rebate_for_spend(TIERS, spend)[1] for spend in spends]
    assert rebates == sorted(rebates)


def test_property_min_max_and_score_bounds() -> None:
    rng = random.Random(13)
    for _ in range(200):
        band = min_max(
            rng.uniform(0, 50),
            rng.uniform(0, 50),
            rng.randint(0, 60),
            rng.randint(1, 90),
            rng.choice([80, 90, 95, 99]),
        )
        assert band.max_quantity >= band.min_quantity >= band.safety_stock
        decided = rng.randint(0, 50)
        score = vmi_score(rng.randint(0, 500), 50, 200, decided, rng.randint(0, decided))
        assert 0 <= score <= 10000


def test_property_higher_min_trades_holding_for_stockout() -> None:
    rng = random.Random(17)
    for _ in range(100):
        mean, stddev = rng.uniform(0.5, 20), rng.uniform(0.5, 20)
        lead = rng.randint(1, 30)
        low = band_cost(mean, stddev, lead, 10, 110, 1000, 2000, 5000)
        high = band_cost(mean, stddev, lead, 60, 160, 1000, 2000, 5000)
        assert high.holding_cents_per_year > low.holding_cents_per_year
        assert high.stockout_cents_per_year <= low.stockout_cents_per_year
