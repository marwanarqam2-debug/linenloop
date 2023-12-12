"""Load profiles from meter history: shape, load factor, forecast.

Cumulative readings become intervals; intervals are spread over the
clock hours they touch (pro-rata by minutes, conserving milli-kWh)
to build an hour-of-week profile. Load factor -- average over peak
demand -- is the number that decides whether demand charges or
energy charges dominate a bill, and the profile forecast is simply
the historical shape replayed, labelled as such rather than dressed
up as a model.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from linenloop import arithmetic
from linenloop import energy_common as ec
from linenloop import validation as v
from linenloop.db import Database
from linenloop.errors import NotFoundError
from linenloop.tariff_billing import meter_intervals


def hourly_buckets(intervals: list[tuple[datetime, int, int]]) -> dict[tuple[int, int], int]:
    """Milli-kWh by (weekday, hour), intervals split pro-rata by minute."""
    buckets: dict[tuple[int, int], int] = {}
    for start, minutes, milli_kwh in intervals:
        pieces: list[tuple[tuple[int, int], int]] = []
        cursor, remaining = start, minutes
        while remaining > 0:
            span = min(remaining, 60 - cursor.minute)
            pieces.append(((cursor.weekday(), cursor.hour), span))
            cursor += timedelta(minutes=span)
            remaining -= span
        shares = ec.largest_remainder(milli_kwh, [span for _, span in pieces])
        for (key, _), share in zip(pieces, shares, strict=True):
            buckets[key] = buckets.get(key, 0) + share
    return buckets


def profile_report(db: Database, meter_code: str, start: str, end: str) -> dict[str, Any]:
    """Hour-of-week shape, peak/average demand and load factor."""
    intervals = meter_intervals(db, meter_code, start, end)
    if not intervals:
        raise NotFoundError(f"meter {meter_code} has no intervals in the window")
    buckets = hourly_buckets(intervals)
    total_milli = sum(milli for _, _, milli in intervals)
    total_minutes = sum(minutes for _, minutes, _ in intervals)
    peak_milli_kw = max(arithmetic.ceil_div(milli * 60, minutes) for _, minutes, milli in intervals)
    average_milli_kw = arithmetic.round_div(total_milli * 60, total_minutes)
    by_hour: list[dict[str, Any]] = [
        {"weekday": ec.WEEKDAY_NAMES[day], "hour": hour, "milli_kwh": milli}
        for (day, hour), milli in sorted(buckets.items())
    ]
    peak_bucket = max(by_hour, key=lambda row: int(row["milli_kwh"]))
    night_milli = sum(milli for (_, hour), milli in buckets.items() if hour < 6 or hour >= 22)
    return {
        "meter_code": meter_code,
        "period_start": start,
        "period_end": end,
        "intervals": len(intervals),
        "consumption_milli_kwh": total_milli,
        "peak_milli_kw": peak_milli_kw,
        "average_milli_kw": average_milli_kw,
        "load_factor_bps": (average_milli_kw * 10000 // peak_milli_kw if peak_milli_kw else 0),
        "night_share_bps": night_milli * 10000 // total_milli if total_milli else 0,
        "peak_bucket": peak_bucket,
        "by_hour": by_hour,
    }


def forecast_week(
    db: Database, meter_code: str, start: str, end: str, weeks: int = 1
) -> dict[str, Any]:
    """Replay the historical weekly shape for ``weeks`` future weeks.

    The window should span whole weeks; the forecast divides by the
    number of weeks observed (rounded) so a four-week history does
    not forecast four weeks of energy as one.
    """
    v.require_int(weeks, "forecast weeks", 1, 52)
    report = profile_report(db, meter_code, start, end)
    span_days = (
        v.parse_moment(end, "window end").date() - v.parse_moment(start, "window start").date()
    ).days
    observed_weeks = max(1, round(span_days / 7))
    weekly_milli = arithmetic.round_div(int(report["consumption_milli_kwh"]), observed_weeks)
    return {
        "meter_code": meter_code,
        "observed_weeks": observed_weeks,
        "forecast_weeks": weeks,
        "weekly_milli_kwh": weekly_milli,
        "forecast_milli_kwh": weekly_milli * weeks,
        "peak_milli_kw": report["peak_milli_kw"],
        "load_factor_bps": report["load_factor_bps"],
        "basis": "historical shape replay",
    }


def top_hours(report: dict[str, Any], count: int = 5) -> list[dict[str, Any]]:
    """The heaviest hour-of-week buckets: where peak shaving pays."""
    v.require_int(count, "count", 1, 168)
    ranked = sorted(report["by_hour"], key=lambda row: -int(row["milli_kwh"]))
    return ranked[:count]


def coincident_share_bps(report: dict[str, Any], weekday: int, hour: int) -> int:
    """Share of consumption in one hour-of-week bucket, basis points."""
    total = int(report["consumption_milli_kwh"])
    if total <= 0:
        return 0
    bucket = sum(
        int(row["milli_kwh"])
        for row in report["by_hour"]
        if row["weekday"] == ec.WEEKDAY_NAMES[weekday] and row["hour"] == hour
    )
    return bucket * 10000 // total
