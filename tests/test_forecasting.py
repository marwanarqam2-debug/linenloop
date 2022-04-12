"""Forecasting: seasonality, level, trend, par maths, backtest honesty."""

from __future__ import annotations

import random
from datetime import date, timedelta

import pytest

from linenloop.errors import ValidationError
from linenloop.forecasting import (
    Observation,
    backtest,
    ewma_level,
    forecast,
    linear_trend,
    recommend_par,
    service_z,
    weekday_seasonality,
)

START = date(2027, 1, 4)  # a Monday


def history(days: int, fn: object) -> list[Observation]:
    return [Observation(START + timedelta(days=i), float(fn(i))) for i in range(days)]  # type: ignore[operator]


def test_weekday_seasonality_finds_weekend_spike() -> None:
    # Weekends double: index should show Sat/Sun near 1.56, weekdays 0.78.
    obs = history(70, lambda i: 200 if (START + timedelta(days=i)).weekday() >= 5 else 100)
    index = weekday_seasonality(obs)
    assert index[5] > 1.4 and index[6] > 1.4
    assert index[0] < 0.9
    assert abs(sum(index) / 7 - 1.0) < 1e-9


def test_flat_history_forecasts_flat_with_zero_spread() -> None:
    result = forecast(history(28, lambda i: 100), 7)
    assert all(abs(point.expected - 100) < 1e-6 for point in result.points)
    assert result.residual_stddev == 0
    assert result.total_expected == pytest.approx(700)


def test_trend_is_detected_and_projected() -> None:
    obs = history(56, lambda i: 100 + i)  # +1 per day
    assert linear_trend(obs) == pytest.approx(1.0, abs=0.05)
    result = forecast(obs, 7)
    assert result.points[-1].expected > result.points[0].expected
    no_trend = forecast(obs, 7, use_trend=False)
    assert no_trend.trend_per_day == 0


def test_ewma_weights_recent_values() -> None:
    assert ewma_level([100.0] * 10) == 100.0
    assert ewma_level([0.0, 100.0], alpha=0.5) == 50.0
    with pytest.raises(ValidationError):
        ewma_level([], alpha=0.3)
    with pytest.raises(ValidationError):
        ewma_level([1.0], alpha=0)


def test_par_recommendation_covers_lead_demand_plus_safety() -> None:
    rng = random.Random(7)
    obs = history(84, lambda i: 100 + rng.randint(-20, 20))
    rec = recommend_par(obs, lead_days=3, service_level_percent=95, current_par=250)
    assert rec.expected_lead_demand == pytest.approx(300, abs=40)
    assert rec.safety_stock > 0
    assert rec.recommended_par >= rec.expected_lead_demand
    assert rec.change == rec.recommended_par - 250
    higher = recommend_par(obs, lead_days=3, service_level_percent=99)
    assert higher.recommended_par >= rec.recommended_par
    assert service_z(95) == pytest.approx(1.645)
    assert service_z(50) == 0.0
    with pytest.raises(ValidationError):
        service_z(100)


def test_backtest_scores_held_out_week() -> None:
    obs = history(
        84,
        lambda i: (200 if (START + timedelta(days=i)).weekday() >= 5 else 100) + (i % 3),
    )
    score = backtest(obs, horizon_days=7)
    assert score.points == 7
    assert score.mean_absolute_error < 25
    assert score.mean_absolute_percent_error is not None
    assert 0 <= score.interval_coverage_bps <= 10000
    with pytest.raises(ValidationError):
        backtest(history(10, lambda i: 100), horizon_days=7)


def test_history_validation_is_loud() -> None:
    with pytest.raises(ValidationError, match="at least 7"):
        forecast(history(3, lambda i: 100), 7)
    duplicate = history(14, lambda i: 100)
    duplicate.append(Observation(START, 50))
    with pytest.raises(ValidationError, match="duplicate"):
        forecast(duplicate, 7)
    negative = history(14, lambda i: -5 if i == 3 else 100)
    with pytest.raises(ValidationError, match="finite"):
        forecast(negative, 7)
    with pytest.raises(ValidationError, match="horizon"):
        forecast(history(14, lambda i: 100), 0)


def test_seeded_seasonal_series_forecast_tracks_pattern() -> None:
    rng = random.Random(42)
    factors = [0.8, 0.8, 0.9, 1.0, 1.2, 1.6, 1.4]

    def gen(i: int) -> float:
        day = START + timedelta(days=i)
        return 120 * factors[day.weekday()] + rng.gauss(0, 6)

    obs = history(140, gen)
    result = forecast(obs, 14)
    saturdays = [p for p in result.points if p.day.weekday() == 5]
    mondays = [p for p in result.points if p.day.weekday() == 0]
    assert saturdays and mondays
    assert min(p.expected for p in saturdays) > max(p.expected for p in mondays) * 1.4
    for point in result.points:
        assert point.low <= point.expected <= point.high
        assert point.low >= 0
