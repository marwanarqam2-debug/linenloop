"""Textile wear trends and replacement economics.

Split from textile_vocabulary: least-squares trend slope over
lab measurements, trend direction by lab kind, and discounted
replacement cost. Pure arithmetic over dated points and integer
cents; no database access."""

from __future__ import annotations

from datetime import date

from linenloop.textile_vocabulary import HIGHER_IS_BETTER


def trend_slope_per_30d(points: list[tuple[date, float]]) -> float:
    """Least-squares slope of value against time, scaled to 30 days.

    One point (or several on one day) has no trend; returning zero
    rather than dividing by a zero variance keeps callers honest --
    they report ``flat`` and the sample size alongside.
    """
    if len(points) < 2:
        return 0.0
    origin = points[0][0]
    xs = [float((day - origin).days) for day, _ in points]
    ys = [value for _, value in points]
    mean_x = sum(xs) / len(xs)
    mean_y = sum(ys) / len(ys)
    variance = sum((x - mean_x) ** 2 for x in xs)
    if variance == 0:
        return 0.0
    slope = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys, strict=True)) / variance
    return round(slope * 30, 4)


def trend_direction(kind: str, slope_per_30d: float) -> str:
    if slope_per_30d == 0:
        return "flat"
    improving = slope_per_30d > 0 if kind in HIGHER_IS_BETTER else slope_per_30d < 0
    return "improving" if improving else "worsening"


def replacement_npv_cents(
    replacement_cents: int,
    life_washes: int,
    remaining_washes: int,
    discount_bps: int,
    washes_per_year: int,
) -> int:
    """Present cost of buying new to cover the remaining washes.

    Buying new now also buys the washes beyond the horizon, so the
    residual value of the new piece after ``remaining_washes`` --
    straight-line over its life -- is credited back, discounted at
    the annual rate over the years those washes take. That credit is
    what makes repair-versus-replace a fair fight instead of
    comparing a patch against a whole new piece.
    """
    if remaining_washes <= 0:
        return replacement_cents
    residual = replacement_cents * (life_washes - remaining_washes) / life_washes
    years = remaining_washes / washes_per_year
    discounted = residual / (1 + discount_bps / 10000) ** years
    value: float = replacement_cents - discounted
    return round(value)
