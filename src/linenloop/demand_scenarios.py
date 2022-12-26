"""Demand scenarios built from delivery history.

Weekly delivered quantity per contract/item is the series planners
actually staff against. It is zero-filled across calendar weeks (a
week with no delivery is information, not a gap), fitted with a
least-squares level/trend, and projected as seeded paths that add
Gaussian residual noise floored at zero -- demand cannot be negative,
and the floor is stated because it lifts the path mean when the level
is low relative to the spread.

Backtesting holds out the last weeks and scores the same fit honestly
(MAPE in bps), and seasonality indices refuse to speak for buckets with
too few observations instead of dressing noise up as a pattern.
"""

from __future__ import annotations

import math
import statistics
from datetime import date, timedelta
from typing import Any

from linenloop import validation as v
from linenloop.contracts import get_contract
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.items import get_item
from linenloop.sim_core import RngStreams, bps_of, percentile

MIN_WEEKS = 4
MAX_PATHS = 10000


def _week_start(day: date) -> date:
    return day - timedelta(days=day.weekday())


def weekly_history(db: Database, contract_code: str, item_code: str) -> list[dict[str, Any]]:
    """Delivered quantity per ISO week (Monday start), zero-filled."""
    contract = get_contract(db, contract_code)
    item = get_item(db, item_code)
    rows = db.query(
        "SELECT d.scheduled_on AS day, SUM(dl.quantity_actual) AS quantity,"
        " COUNT(DISTINCT d.id) AS deliveries"
        " FROM delivery_lines dl JOIN deliveries d ON d.id = dl.delivery_id"
        " WHERE d.contract_id = ? AND dl.item_id = ? AND dl.kind = 'deliver'"
        "   AND d.status = 'delivered' AND COALESCE(dl.quantity_actual, 0) > 0"
        " GROUP BY d.scheduled_on ORDER BY d.scheduled_on",
        (contract["id"], item["id"]),
    )
    if not rows:
        raise ValidationError(f"no delivered history for {item_code} on contract {contract_code}")
    by_week: dict[date, dict[str, int]] = {}
    for row in rows:
        week = _week_start(v.parse_date(str(row["day"])))
        entry = by_week.setdefault(week, {"quantity": 0, "deliveries": 0})
        entry["quantity"] += int(row["quantity"])
        entry["deliveries"] += int(row["deliveries"])
    first, last = min(by_week), max(by_week)
    history: list[dict[str, Any]] = []
    cursor = first
    while cursor <= last:
        entry = by_week.get(cursor, {"quantity": 0, "deliveries": 0})
        history.append(
            {
                "week_start": cursor.isoformat(),
                "quantity": entry["quantity"],
                "deliveries": entry["deliveries"],
            }
        )
        cursor += timedelta(days=7)
    return history


def fit_trend(values: list[int]) -> dict[str, Any]:
    """Least-squares level/trend over week index, with residual spread.

    Level is the fitted value at week 0; ``next_week_milli`` is the
    fitted value one week past the data, the anchor paths grow from.
    R-squared in bps says how much of the variance the trend explains;
    a low value warns that the residual noise dominates the signal.
    """
    if len(values) < MIN_WEEKS:
        raise ValidationError(f"demand fitting needs at least {MIN_WEEKS} weeks, got {len(values)}")
    for value in values:
        v.require_int(value, "weekly quantity", minimum=0)
    count = len(values)
    xs = list(range(count))
    x_mean = statistics.fmean(xs)
    y_mean = statistics.fmean(values)
    denominator = sum((x - x_mean) ** 2 for x in xs)
    slope = (
        sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, values, strict=True)) / denominator
        if denominator
        else 0.0
    )
    level = y_mean - slope * x_mean
    residuals = [y - (level + slope * x) for x, y in zip(xs, values, strict=True)]
    residual_stdev = statistics.pstdev(residuals) if count > 1 else 0.0
    total_variance = sum((y - y_mean) ** 2 for y in values)
    residual_variance = sum(r**2 for r in residuals)
    r_squared_bps = (
        round(10000 * (1 - residual_variance / total_variance)) if total_variance else None
    )
    return {
        "weeks": count,
        "level_milli": round(level * 1000),
        "slope_milli_per_week": round(slope * 1000),
        "mean_milli": round(y_mean * 1000),
        "residual_stdev_milli": round(residual_stdev * 1000),
        "r_squared_bps": r_squared_bps,
        "next_week_milli": round((level + slope * count) * 1000),
        "last_quantity": values[-1],
    }


def generate_paths(
    values: list[int],
    horizon_weeks: int,
    *,
    paths: int = 200,
    seed: int = 1,
    include_paths: bool = False,
) -> dict[str, Any]:
    """Seeded future weekly demand paths around the fitted trend.

    Each path-week is trend plus Gaussian residual noise, floored at
    zero and rounded to whole pieces. Per-week p10/p50/p90 across paths
    is the planning band; the raw paths are opt-in because 200 paths
    of 26 weeks is a lot of JSON to print by accident.
    """
    v.require_int(horizon_weeks, "horizon weeks", 1, 260)
    v.require_int(paths, "paths", 1, MAX_PATHS)
    fit = fit_trend(values)
    level = int(fit["level_milli"]) / 1000
    slope = int(fit["slope_milli_per_week"]) / 1000
    spread = int(fit["residual_stdev_milli"]) / 1000
    origin = len(values)
    rng = RngStreams(seed).stream("demand-paths")
    all_paths: list[list[int]] = []
    for _ in range(paths):
        path: list[int] = []
        for step in range(horizon_weeks):
            expected = level + slope * (origin + step)
            noisy = expected + (rng.gauss(0, spread) if spread else 0.0)
            path.append(max(0, round(noisy)))
        all_paths.append(path)
    weeks: list[dict[str, Any]] = []
    for step in range(horizon_weeks):
        column = [path[step] for path in all_paths]
        weeks.append(
            {
                "week_offset": step + 1,
                "expected_milli": round(max(0.0, level + slope * (origin + step)) * 1000),
                "mean_milli": round(statistics.fmean(column) * 1000),
                "p10": percentile(column, 10),
                "p50": percentile(column, 50),
                "p90": percentile(column, 90),
            }
        )
    totals = [sum(path) for path in all_paths]
    result: dict[str, Any] = {
        "fit": fit,
        "horizon_weeks": horizon_weeks,
        "paths": paths,
        "seed": seed,
        "weeks": weeks,
        "total_mean_milli": round(statistics.fmean(totals) * 1000),
        "total_p10": percentile(totals, 10),
        "total_p50": percentile(totals, 50),
        "total_p90": percentile(totals, 90),
    }
    if include_paths:
        result["path_values"] = all_paths
    return result


def backtest_weekly(values: list[int], holdout_weeks: int = 4) -> dict[str, Any]:
    """Fit all but the last ``holdout_weeks`` and score the forecast.

    MAPE skips zero-actual weeks (dividing by zero demand is undefined,
    not infinite error) and reports how many weeks it scored; if every
    holdout week was zero, MAPE is None rather than a fabricated 0.
    """
    v.require_int(holdout_weeks, "holdout weeks", 1, 52)
    if len(values) < MIN_WEEKS + holdout_weeks:
        raise ValidationError(
            f"backtesting {holdout_weeks} weeks needs at least"
            f" {MIN_WEEKS + holdout_weeks} weeks of history, got {len(values)}"
        )
    train, actual = values[:-holdout_weeks], values[-holdout_weeks:]
    fit = fit_trend(train)
    level = int(fit["level_milli"]) / 1000
    slope = int(fit["slope_milli_per_week"]) / 1000
    spread = int(fit["residual_stdev_milli"]) / 1000
    rows: list[dict[str, Any]] = []
    absolute_errors: list[float] = []
    percent_errors: list[float] = []
    covered = 0
    for step, observed in enumerate(actual):
        expected = max(0.0, level + slope * (len(train) + step))
        error = expected - observed
        absolute_errors.append(abs(error))
        if observed > 0:
            percent_errors.append(abs(error) / observed)
        # ~80% interval from the residual spread, as in forecasting.py.
        if expected - 1.282 * spread <= observed <= expected + 1.282 * spread:
            covered += 1
        rows.append(
            {
                "week_offset": step + 1,
                "actual": observed,
                "expected_milli": round(expected * 1000),
                "error_milli": round(error * 1000),
            }
        )
    return {
        "holdout_weeks": holdout_weeks,
        "train_weeks": len(train),
        "fit": fit,
        "weeks": rows,
        "mae_milli": round(statistics.fmean(absolute_errors) * 1000),
        "bias_milli": round(statistics.fmean([int(row["error_milli"]) for row in rows])),
        "mape_bps": (round(statistics.fmean(percent_errors) * 10000) if percent_errors else None),
        "mape_weeks_scored": len(percent_errors),
        "interval_coverage_bps": bps_of(covered, holdout_weeks),
    }


def seasonality_indices(
    dated: list[tuple[date, int]], *, min_observations: int = 3
) -> dict[str, Any]:
    """Weekday and month demand indices (1000 = average) with a guard.

    Buckets below ``min_observations`` report ``index_milli: None``:
    two Decembers do not make a seasonality claim, and a planner
    reading 1400 would staff for it. Indices are bucket mean over
    overall mean, not renormalised, so missing buckets stay visible.
    """
    v.require_int(min_observations, "min observations", 1, 1000)
    if not dated:
        raise ValidationError("seasonality needs at least one dated observation")
    for _, quantity in dated:
        v.require_int(quantity, "quantity", minimum=0)
    overall = statistics.fmean([quantity for _, quantity in dated])

    def bucket(key: int, groups: dict[int, list[int]]) -> dict[str, Any]:
        values = groups.get(key, [])
        index = (
            round(statistics.fmean(values) / overall * 1000)
            if len(values) >= min_observations and overall > 0
            else None
        )
        return {"observations": len(values), "index_milli": index}

    by_weekday: dict[int, list[int]] = {}
    by_month: dict[int, list[int]] = {}
    for day, quantity in dated:
        by_weekday.setdefault(day.weekday(), []).append(quantity)
        by_month.setdefault(day.month, []).append(quantity)
    names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    return {
        "observations": len(dated),
        "overall_mean_milli": round(overall * 1000),
        "min_observations": min_observations,
        "weekday": [
            {"weekday": day, "name": names[day], **bucket(day, by_weekday)} for day in range(7)
        ],
        "month": [{"month": month, **bucket(month, by_month)} for month in range(1, 13)],
    }


def _daily_history(db: Database, contract_code: str, item_code: str) -> list[tuple[date, int]]:
    contract = get_contract(db, contract_code)
    item = get_item(db, item_code)
    rows = db.query(
        "SELECT d.scheduled_on AS day, SUM(dl.quantity_actual) AS quantity"
        " FROM delivery_lines dl JOIN deliveries d ON d.id = dl.delivery_id"
        " WHERE d.contract_id = ? AND dl.item_id = ? AND dl.kind = 'deliver'"
        "   AND d.status = 'delivered' AND COALESCE(dl.quantity_actual, 0) > 0"
        " GROUP BY d.scheduled_on ORDER BY d.scheduled_on",
        (contract["id"], item["id"]),
    )
    if not rows:
        raise ValidationError(f"no delivered history for {item_code} on contract {contract_code}")
    return [(v.parse_date(str(row["day"])), int(row["quantity"])) for row in rows]


def demand_paths_db(
    db: Database,
    contract_code: str,
    item_code: str,
    horizon_weeks: int = 12,
    *,
    paths: int = 200,
    seed: int = 1,
) -> dict[str, Any]:
    history = weekly_history(db, contract_code, item_code)
    values = [int(row["quantity"]) for row in history]
    result = generate_paths(values, horizon_weeks, paths=paths, seed=seed)
    result.update(
        {
            "contract_code": contract_code,
            "item_code": item_code,
            "history_weeks": len(history),
            "history_first_week": history[0]["week_start"],
            "history_last_week": history[-1]["week_start"],
        }
    )
    return result


def backtest_db(
    db: Database, contract_code: str, item_code: str, holdout_weeks: int = 4
) -> dict[str, Any]:
    history = weekly_history(db, contract_code, item_code)
    values = [int(row["quantity"]) for row in history]
    result = backtest_weekly(values, holdout_weeks)
    result.update(
        {
            "contract_code": contract_code,
            "item_code": item_code,
            "history_weeks": len(history),
        }
    )
    return result


def seasonality_db(
    db: Database,
    contract_code: str,
    item_code: str,
    *,
    min_observations: int = 3,
) -> dict[str, Any]:
    """Seasonality over delivery days only (non-delivery days excluded).

    Zero-filling non-delivery weekdays would make the index measure
    the delivery calendar instead of demand, so only days with an
    actual delivery count as observations here.
    """
    dated = _daily_history(db, contract_code, item_code)
    result = seasonality_indices(dated, min_observations=min_observations)
    result.update({"contract_code": contract_code, "item_code": item_code})
    return result


def trend_projection_milli(values: list[int], weeks_ahead: int) -> int:
    """Fitted demand ``weeks_ahead`` past the data, floored at zero."""
    v.require_int(weeks_ahead, "weeks ahead", 1, 260)
    fit = fit_trend(values)
    projected = int(fit["level_milli"]) + int(fit["slope_milli_per_week"]) * (
        len(values) + weeks_ahead - 1
    )
    return max(0, projected)


def residual_cv_bps(values: list[int]) -> int | None:
    """Residual spread as bps of the mean: how noisy the series is."""
    fit = fit_trend(values)
    mean = int(fit["mean_milli"])
    if mean == 0:
        return None
    return bps_of(int(fit["residual_stdev_milli"]), mean)


def weeks_to_reach(values: list[int], target: int) -> int | None:
    """Weeks until the trend reaches ``target``; None if it never does."""
    v.require_int(target, "target", minimum=0)
    fit = fit_trend(values)
    slope = int(fit["slope_milli_per_week"])
    next_week = int(fit["next_week_milli"])
    if next_week >= target * 1000:
        return 1
    if slope <= 0:
        return None
    return 1 + math.ceil((target * 1000 - next_week) / slope)
