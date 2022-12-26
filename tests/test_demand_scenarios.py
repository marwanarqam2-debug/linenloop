"""Demand scenarios: weekly history, trend fit, paths, backtest."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from conftest import ACTOR
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.customers import add_customer
from linenloop.db import Database
from linenloop.deliveries import (
    add_delivery_line,
    complete_delivery,
    dispatch_delivery,
    pick_delivery,
    plan_delivery,
)
from linenloop.demand_scenarios import (
    backtest_db,
    backtest_weekly,
    demand_paths_db,
    fit_trend,
    generate_paths,
    seasonality_db,
    seasonality_indices,
    weekly_history,
    weeks_to_reach,
)
from linenloop.errors import NotFoundError, ValidationError
from linenloop.inventory import receive_stock
from linenloop.items import add_item


def test_fit_trend_exact_on_linear_series() -> None:
    fit = fit_trend([100, 110, 120, 130])
    assert fit["level_milli"] == 100000
    assert fit["slope_milli_per_week"] == 10000
    assert fit["mean_milli"] == 115000
    assert fit["residual_stdev_milli"] == 0
    assert fit["r_squared_bps"] == 10000
    assert fit["next_week_milli"] == 140000
    assert weeks_to_reach([100, 110, 120, 130], 200) == 7
    assert weeks_to_reach([130, 120, 110, 100], 200) is None
    with pytest.raises(ValidationError):
        fit_trend([100, 110, 120])


def test_fit_trend_flat_series() -> None:
    fit = fit_trend([50, 50, 50, 50, 50])
    assert fit["slope_milli_per_week"] == 0
    assert fit["level_milli"] == 50000
    assert fit["r_squared_bps"] is None  # no variance to explain


def test_generate_paths_deterministic_without_residuals() -> None:
    result = generate_paths([100, 110, 120, 130], 3, paths=50, seed=1)
    assert [row["expected_milli"] for row in result["weeks"]] == [
        140000,
        150000,
        160000,
    ]
    assert [row["p50"] for row in result["weeks"]] == [140, 150, 160]
    assert result["total_p50"] == 450
    other_seed = generate_paths([100, 110, 120, 130], 3, paths=50, seed=99)
    assert result["weeks"] == other_seed["weeks"]


def test_generate_paths_seeded_reproducible_and_floored() -> None:
    values = [80, 120, 90, 130, 85, 125, 95, 135]
    first = generate_paths(values, 6, paths=200, seed=7, include_paths=True)
    replay = generate_paths(values, 6, paths=200, seed=7, include_paths=True)
    other = generate_paths(values, 6, paths=200, seed=8, include_paths=True)
    assert first["path_values"] == replay["path_values"]
    assert first["path_values"] != other["path_values"]
    assert all(qty >= 0 for path in first["path_values"] for qty in path)
    for row in first["weeks"]:
        assert row["p10"] <= row["p50"] <= row["p90"]
    # Path mean tracks the trend within residual noise: spread is
    # ~20, so the mean of 200 paths has SE ~1.4; allow 10.
    for row in first["weeks"]:
        assert abs(row["mean_milli"] - row["expected_milli"]) <= 10000


def test_backtest_perfect_on_linear_series() -> None:
    values = [100 + 10 * week for week in range(12)]
    result = backtest_weekly(values, holdout_weeks=4)
    assert result["train_weeks"] == 8
    assert result["mae_milli"] == 0
    assert result["bias_milli"] == 0
    assert result["mape_bps"] == 0
    assert result["mape_weeks_scored"] == 4
    assert result["interval_coverage_bps"] == 10000
    assert [row["actual"] for row in result["weeks"]] == [180, 190, 200, 210]
    with pytest.raises(ValidationError):
        backtest_weekly([100, 110, 120, 130], holdout_weeks=4)


def test_backtest_scores_noisy_series_honestly() -> None:
    values = [100, 130, 90, 140, 110, 120, 100, 150, 130, 110, 160, 140]
    result = backtest_weekly(values, holdout_weeks=4)
    assert result["mae_milli"] > 0
    assert result["mape_bps"] is not None and result["mape_bps"] > 0
    assert 0 <= result["interval_coverage_bps"] <= 10000


def test_seasonality_indices_with_minimum_observation_guard() -> None:
    monday = date(2027, 1, 4)
    assert monday.weekday() == 0
    dated: list[tuple[date, int]] = []
    for week in range(4):
        dated.append((monday + timedelta(days=7 * week), 200))
        dated.append((monday + timedelta(days=7 * week + 1), 100))
    for week in range(2):
        dated.append((monday + timedelta(days=7 * week + 2), 50))
    result = seasonality_indices(dated, min_observations=3)
    # Overall mean = (4*200 + 4*100 + 2*50) / 10 = 130.
    assert result["overall_mean_milli"] == 130000
    weekday = {row["name"]: row for row in result["weekday"]}
    assert weekday["mon"]["index_milli"] == 1538
    assert weekday["tue"]["index_milli"] == 769
    # Only two Wednesdays: the guard refuses to publish an index.
    assert weekday["wed"]["observations"] == 2
    assert weekday["wed"]["index_milli"] is None
    assert weekday["sun"]["observations"] == 0
    assert weekday["sun"]["index_milli"] is None
    months = {row["month"]: row for row in result["month"]}
    assert months[1]["observations"] == 10
    assert months[6]["index_milli"] is None


def _seed_weekly_deliveries(db: Database, weeks: int = 12, skip_week: int = 5) -> date:
    add_customer(db, ACTOR, "HTL-01", "Harbour Hotel", "hotel")
    add_item(db, ACTOR, "SHT-Q", "Queen sheet", "sheet", 185, 2400, weight_grams=500)
    add_contract(
        db,
        ACTOR,
        "C-1",
        "HTL-01",
        "2027-01-01",
        delivery_weekdays="mon,tue,wed,thu,fri,sat,sun",
    )
    set_contract_line(db, ACTOR, "C-1", "SHT-Q", 500)
    set_contract_status(db, ACTOR, "C-1", "active")
    receive_stock(db, ACTOR, "SHT-Q", 100000)
    monday = date(2027, 1, 4)
    for week in range(weeks):
        if week == skip_week:
            continue
        day = monday + timedelta(days=7 * week)
        code = f"D-{week + 1:02d}"
        quantity = 100 + 10 * week
        plan_delivery(db, ACTOR, code, "C-1", day.isoformat())
        add_delivery_line(db, ACTOR, code, "SHT-Q", "deliver", quantity)
        pick_delivery(db, ACTOR, code)
        dispatch_delivery(db, ACTOR, code)
        complete_delivery(db, ACTOR, code, delivered={"SHT-Q": quantity})
    return monday


def test_weekly_history_zero_fills_missing_weeks(db: Database) -> None:
    monday = _seed_weekly_deliveries(db)
    history = weekly_history(db, "C-1", "SHT-Q")
    assert len(history) == 12
    assert history[0]["week_start"] == monday.isoformat()
    assert [row["quantity"] for row in history] == [
        100,
        110,
        120,
        130,
        140,
        0,
        160,
        170,
        180,
        190,
        200,
        210,
    ]
    assert history[5]["deliveries"] == 0
    with pytest.raises(NotFoundError):
        weekly_history(db, "C-1", "NOPE")


def test_demand_paths_and_backtest_from_db(db: Database) -> None:
    _seed_weekly_deliveries(db, skip_week=-1)
    paths = demand_paths_db(db, "C-1", "SHT-Q", 4, paths=100, seed=4)
    assert paths["history_weeks"] == 12
    assert paths["fit"]["slope_milli_per_week"] == 10000
    assert [row["p50"] for row in paths["weeks"]] == [220, 230, 240, 250]
    replay = demand_paths_db(db, "C-1", "SHT-Q", 4, paths=100, seed=4)
    assert paths == replay

    backtest = backtest_db(db, "C-1", "SHT-Q", holdout_weeks=4)
    assert backtest["mape_bps"] == 0
    assert backtest["history_weeks"] == 12

    seasonality = seasonality_db(db, "C-1", "SHT-Q", min_observations=3)
    weekday = {row["name"]: row for row in seasonality["weekday"]}
    assert weekday["mon"]["observations"] == 12
    assert weekday["mon"]["index_milli"] == 1000
    assert weekday["tue"]["index_milli"] is None
