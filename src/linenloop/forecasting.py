"""Demand forecasting from delivery history: pure derivation.

Hotels do not use linen evenly: weekends spike, weekdays sag. The model
here is intentionally transparent -- a weekday seasonal index over an
exponentially-weighted level, with an optional linear trend -- because a
par-level recommendation an operator cannot explain is one they will not
trust. Every forecast carries an interval from the observed residual
spread, and backtesting reports error honestly instead of hiding it.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, pstdev

from linenloop.errors import ValidationError

# One-sided normal quantiles for the service levels operators actually
# pick; anything else is interpolated and documented as approximate.
_SERVICE_Z: dict[int, float] = {80: 0.842, 85: 1.036, 90: 1.282, 95: 1.645, 97: 1.881, 99: 2.326}


def service_z(service_level_percent: int) -> float:
    if not 50 <= service_level_percent <= 99:
        raise ValidationError("service level must be between 50 and 99 percent")
    if service_level_percent in _SERVICE_Z:
        return _SERVICE_Z[service_level_percent]
    points = sorted(_SERVICE_Z.items())
    for (low_level, low_z), (high_level, high_z) in itertools.pairwise(points):
        if low_level < service_level_percent < high_level:
            share = (service_level_percent - low_level) / (high_level - low_level)
            return low_z + share * (high_z - low_z)
    return 0.0  # 50 percent: the mean itself


@dataclass(frozen=True)
class Observation:
    day: date
    quantity: float


@dataclass(frozen=True)
class ForecastPoint:
    day: date
    expected: float
    low: float
    high: float


@dataclass(frozen=True)
class Forecast:
    points: tuple[ForecastPoint, ...]
    level: float
    weekday_index: tuple[float, ...]  # Mon..Sun multipliers, mean ~1
    trend_per_day: float
    residual_stddev: float
    observations: int

    @property
    def total_expected(self) -> float:
        return sum(point.expected for point in self.points)


def _validate_history(history: list[Observation]) -> list[Observation]:
    if len(history) < 7:
        raise ValidationError(f"forecasting needs at least 7 days of history, got {len(history)}")
    ordered = sorted(history, key=lambda obs: obs.day)
    for obs in ordered:
        if obs.quantity < 0 or not math.isfinite(obs.quantity):
            raise ValidationError(f"quantity on {obs.day} must be a finite number >= 0")
    days = [obs.day for obs in ordered]
    if len(set(days)) != len(days):
        raise ValidationError("history has duplicate days; aggregate before forecasting")
    return ordered


def weekday_seasonality(history: list[Observation]) -> tuple[float, ...]:
    """Mean quantity per weekday over the overall mean (1.0 = average)."""
    ordered = _validate_history(history)
    overall = mean(obs.quantity for obs in ordered)
    if overall == 0:
        return (1.0,) * 7
    index: list[float] = []
    for weekday in range(7):
        same_day = [obs.quantity for obs in ordered if obs.day.weekday() == weekday]
        index.append(mean(same_day) / overall if same_day else 1.0)
    # Renormalise so the indices average to 1 even with missing weekdays;
    # otherwise a history with no Sundays inflates every other day.
    average = mean(index)
    return tuple(value / average for value in index)


def ewma_level(values: list[float], alpha: float = 0.3) -> float:
    if not values:
        raise ValidationError("cannot level an empty series")
    if not 0 < alpha <= 1:
        raise ValidationError("alpha must be in (0, 1]")
    level = values[0]
    for value in values[1:]:
        level = alpha * value + (1 - alpha) * level
    return level


def linear_trend(history: list[Observation]) -> float:
    """Least-squares slope in quantity per day over the history."""
    ordered = _validate_history(history)
    origin = ordered[0].day
    xs = [float((obs.day - origin).days) for obs in ordered]
    ys = [obs.quantity for obs in ordered]
    x_mean, y_mean = mean(xs), mean(ys)
    denominator = sum((x - x_mean) ** 2 for x in xs)
    if denominator == 0:
        return 0.0
    return sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys, strict=True)) / denominator


def forecast(
    history: list[Observation],
    horizon_days: int,
    *,
    alpha: float = 0.3,
    use_trend: bool = True,
    interval_z: float = 1.282,
) -> Forecast:
    """Forecast the ``horizon_days`` after the last observed day."""
    if not 1 <= horizon_days <= 366:
        raise ValidationError("horizon must be between 1 and 366 days")
    ordered = _validate_history(history)
    index = weekday_seasonality(ordered)
    # Deseasonalise before levelling so a history ending on a weekend
    # does not start the forecast from a spike.
    adjusted = [obs.quantity / index[obs.day.weekday()] for obs in ordered]
    level = ewma_level(adjusted, alpha)
    trend = linear_trend(ordered) if use_trend else 0.0
    residuals = [obs.quantity - level * index[obs.day.weekday()] for obs in ordered]
    spread = pstdev(residuals) if len(residuals) > 1 else 0.0
    last_day = ordered[-1].day
    points: list[ForecastPoint] = []
    for step in range(1, horizon_days + 1):
        day = last_day + timedelta(days=step)
        expected = max(0.0, (level + trend * step) * index[day.weekday()])
        margin = interval_z * spread
        points.append(ForecastPoint(day, expected, max(0.0, expected - margin), expected + margin))
    return Forecast(tuple(points), level, index, trend, spread, len(ordered))


@dataclass(frozen=True)
class ParRecommendation:
    lead_days: int
    service_level_percent: int
    expected_lead_demand: float
    safety_stock: float
    recommended_par: int
    current_par: int | None
    change: int | None


def recommend_par(
    history: list[Observation],
    lead_days: int,
    *,
    service_level_percent: int = 95,
    current_par: int | None = None,
    alpha: float = 0.3,
) -> ParRecommendation:
    """Par covering lead-time demand plus safety stock at a service level.

    Safety stock scales with the square root of lead time (independent
    daily demand), the standard inventory approximation, stated here so
    the number can be challenged rather than merely accepted.
    """
    if not 1 <= lead_days <= 60:
        raise ValidationError("lead days must be between 1 and 60")
    result = forecast(history, lead_days, alpha=alpha)
    expected = result.total_expected
    safety = service_z(service_level_percent) * result.residual_stddev * math.sqrt(lead_days)
    recommended = math.ceil(expected + safety)
    return ParRecommendation(
        lead_days=lead_days,
        service_level_percent=service_level_percent,
        expected_lead_demand=expected,
        safety_stock=safety,
        recommended_par=recommended,
        current_par=current_par,
        change=(recommended - current_par) if current_par is not None else None,
    )


@dataclass(frozen=True)
class Backtest:
    horizon_days: int
    points: int
    mean_absolute_error: float
    mean_absolute_percent_error: float | None
    bias: float
    interval_coverage_bps: int


def backtest(history: list[Observation], horizon_days: int = 7, *, alpha: float = 0.3) -> Backtest:
    """Hold out the last ``horizon_days`` and score the forecast on them."""
    ordered = _validate_history(history)
    if len(ordered) <= horizon_days + 6:
        raise ValidationError(
            f"backtesting {horizon_days} days needs more than {horizon_days + 6} observations"
        )
    train, actual = ordered[:-horizon_days], ordered[-horizon_days:]
    result = forecast(train, horizon_days, alpha=alpha)
    errors = [
        point.expected - obs.quantity for point, obs in zip(result.points, actual, strict=True)
    ]
    absolute = [abs(error) for error in errors]
    percent = [
        abs(error) / obs.quantity
        for error, obs in zip(errors, actual, strict=True)
        if obs.quantity > 0
    ]
    covered = sum(
        1
        for point, obs in zip(result.points, actual, strict=True)
        if point.low <= obs.quantity <= point.high
    )
    return Backtest(
        horizon_days=horizon_days,
        points=len(actual),
        mean_absolute_error=mean(absolute),
        mean_absolute_percent_error=mean(percent) * 100 if percent else None,
        bias=mean(errors),
        interval_coverage_bps=covered * 10000 // len(actual),
    )
