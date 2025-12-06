"""Exact integer summary statistics for simulation results."""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Sequence
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError


def bps_of(part: int, whole: int) -> int:
    """``part / whole`` in basis points, rounded half away from zero."""
    if whole == 0:
        raise ValidationError("basis points of a zero whole are undefined")
    scaled = part * 10000
    quotient, remainder = divmod(abs(scaled), abs(whole))
    if remainder * 2 >= abs(whole):
        quotient += 1
    return quotient if (scaled < 0) == (whole < 0) else -quotient


def ceil_div(numerator: int, denominator: int) -> int:
    """Ceiling division for non-negative numerators (capacity maths)."""
    v.require_int(numerator, "numerator", minimum=0)
    v.require_int(denominator, "denominator", minimum=1)
    return -(-numerator // denominator)


def percentile(values: Sequence[int], percent: int) -> int:
    """Nearest-rank percentile: the smallest value at or above the rank.

    Nearest-rank (rather than interpolation) keeps percentiles in the
    units observed -- a p90 wait of 37 minutes is a wait someone had.
    """
    v.require_int(percent, "percent", 0, 100)
    if not values:
        raise ValidationError("percentile of an empty sample is undefined")
    ordered = sorted(values)
    if percent == 0:
        return ordered[0]
    rank = math.ceil(percent / 100 * len(ordered))
    return ordered[max(1, rank) - 1]


def mean_milli(values: Iterable[int]) -> int:
    """Mean in milli-units, rounded; empty samples are refused."""
    sample = list(values)
    if not sample:
        raise ValidationError("mean of an empty sample is undefined")
    return round(statistics.fmean(sample) * 1000)


def stdev_milli(values: Iterable[int], *, sample: bool = True) -> int:
    """Standard deviation in milli-units (sample by default).

    A single observation has no measurable spread; it reports 0 rather
    than failing, because one finished job is a legitimate run.
    """
    sample_values = list(values)
    if not sample_values:
        raise ValidationError("stdev of an empty sample is undefined")
    if len(sample_values) == 1:
        return 0
    spread = statistics.stdev(sample_values) if sample else statistics.pstdev(sample_values)
    return round(spread * 1000)


def summary_stats(values: Sequence[int]) -> dict[str, Any]:
    """Count/mean/stdev/min/percentiles/max in milli-units where scaled."""
    if not values:
        return {
            "count": 0,
            "mean_milli": None,
            "stdev_milli": None,
            "min": None,
            "p10": None,
            "p50": None,
            "p90": None,
            "p95": None,
            "max": None,
        }
    return {
        "count": len(values),
        "mean_milli": mean_milli(values),
        "stdev_milli": stdev_milli(values),
        "min": min(values),
        "p10": percentile(values, 10),
        "p50": percentile(values, 50),
        "p90": percentile(values, 90),
        "p95": percentile(values, 95),
        "max": max(values),
    }


def confidence_interval_milli(values: Sequence[int], z_milli: int = 1960) -> tuple[int, int]:
    """Normal-approximation CI for the mean, in milli-units.

    ``z_milli`` is the z multiplier times 1000 (1960 ~= 95%). With one
    observation the interval collapses to the mean: no spread is known,
    and inventing one would overstate what the run proved.
    """
    v.require_int(z_milli, "z milli", 1, 10000)
    if not values:
        raise ValidationError("confidence interval of an empty sample is undefined")
    centre = statistics.fmean(values)
    if len(values) == 1:
        return (round(centre * 1000), round(centre * 1000))
    margin = (z_milli / 1000) * statistics.stdev(values) / math.sqrt(len(values))
    return (round((centre - margin) * 1000), round((centre + margin) * 1000))
