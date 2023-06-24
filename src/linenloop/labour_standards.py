"""Labour standards arithmetic: observed time to standard minutes.

A time study turns stopwatch readings into a standard in three
auditable steps: the mean observed time of the readings that survive
outlier screening, scaled by the performance rating (100% = a
qualified operator at a sustainable pace) to normal time, then
grossed up by allowances (personal, fatigue, delay) to standard
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from linenloop.db import Row
from linenloop.errors import ValidationError
from linenloop.production_common import bps_of, ceil_div, div_round
from linenloop.validation import require_choice, require_int

OUTLIER_METHODS = ("none", "iqr", "sigma", "mad")
# Two-sided normal quantiles in milli-units, by confidence percent.
_Z_MILLI = {90: 1645, 95: 1960, 99: 2576}
MAX_RATING_BPS = 20000
MAX_ALLOWANCE_BPS = 10000


def _median(sorted_values: Sequence[int]) -> int:
    n = len(sorted_values)
    mid = n // 2
    if n % 2:
        return sorted_values[mid]
    return div_round(sorted_values[mid - 1] + sorted_values[mid], 2)


def _quartile(sorted_values: Sequence[int], upper: bool) -> int:
    """Tukey hinge: median of the upper/lower half (median excluded)."""
    n = len(sorted_values)
    half = sorted_values[n // 2 + (n % 2) :] if upper else sorted_values[: n // 2]
    return _median(half) if half else sorted_values[0]


def flag_outliers(values: Sequence[int], method: str) -> tuple[int, ...]:
    """Indices of readings the named method screens out."""
    require_choice(method, OUTLIER_METHODS, "outlier method")
    if method == "none" or len(values) < 4:
        return ()
    flagged: list[int] = []
    if method == "iqr":
        ordered = sorted(values)
        q1, q3 = _quartile(ordered, False), _quartile(ordered, True)
        spread = q3 - q1
        # Bounds in half-units to keep the 1.5 factor exact.
        low2, high2 = 2 * q1 - 3 * spread, 2 * q3 + 3 * spread
        flagged = [i for i, value in enumerate(values) if 2 * value < low2 or 2 * value > high2]
    elif method == "sigma":
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1)
        deviation = math.sqrt(variance)
        if deviation > 0:
            flagged = [i for i, value in enumerate(values) if abs(value - mean) > 2 * deviation]
    else:  # mad
        median = _median(sorted(values))
        mad = _median(sorted(abs(value - median) for value in values))
        if mad > 0:
            # 3 * 1.4826 * MAD, kept integral as 44478/10000.
            flagged = [
                i for i, value in enumerate(values) if abs(value - median) * 10000 > 44478 * mad
            ]
    limit = len(values) // 2
    if len(flagged) > limit:
        median = _median(sorted(values))
        flagged = sorted(flagged, key=lambda i: -abs(values[i] - median))[:limit]
    return tuple(sorted(flagged))


def standard_from_observed(observed_mean_milli: int, rating_bps: int, allowance_bps: int) -> Row:
    """Normal and standard milli-minutes from an observed mean."""
    require_int(observed_mean_milli, "observed mean milli-minutes", 1, 100000000)
    require_int(rating_bps, "rating basis points", 1, MAX_RATING_BPS)
    require_int(allowance_bps, "allowance basis points", 0, MAX_ALLOWANCE_BPS)
    normal = div_round(observed_mean_milli * rating_bps, 10000)
    standard = div_round(normal * (10000 + allowance_bps), 10000)
    return {
        "observed_mean_milli_minutes": observed_mean_milli,
        "rating_bps": rating_bps,
        "allowance_bps": allowance_bps,
        "normal_milli_minutes": normal,
        "allowance_milli_minutes": standard - normal,
        "standard_milli_minutes": standard,
    }


def summarise_observations(
    values_milli: Sequence[int],
    rating_bps: int = 10000,
    allowance_bps: int = 1200,
    outlier_method: str = "iqr",
    manually_excluded: Sequence[int] = (),
) -> Row:
    """Full study summary over milli-minute readings."""
    if not values_milli:
        raise ValidationError("a time study needs at least one observation")
    for value in values_milli:
        require_int(value, "observed milli-minutes", 1, 100000000)
    manual = set(manually_excluded)
    for index in manual:
        if not 0 <= index < len(values_milli):
            raise ValidationError(f"excluded observation index out of range: {index}")
    kept_indices = [i for i in range(len(values_milli)) if i not in manual]
    if not kept_indices:
        raise ValidationError("every observation is excluded; nothing to summarise")
    kept = [values_milli[i] for i in kept_indices]
    outlier_positions = flag_outliers(kept, outlier_method)
    outlier_indices = tuple(kept_indices[i] for i in outlier_positions)
    included = [value for i, value in enumerate(kept) if i not in set(outlier_positions)]
    mean = div_round(sum(included), len(included))
    ordered = sorted(included)
    if len(included) > 1:
        variance = sum((value - mean) ** 2 for value in included) / (len(included) - 1)
        stdev = round(math.sqrt(variance))
    else:
        stdev = 0
    result = standard_from_observed(mean, rating_bps, allowance_bps)
    result.update(
        {
            "observations": len(values_milli),
            "included_count": len(included),
            "excluded_count": len(values_milli) - len(included),
            "manual_excluded_indices": sorted(manual),
            "outlier_indices": list(outlier_indices),
            "outlier_method": outlier_method,
            "median_milli_minutes": _median(ordered),
            "min_milli_minutes": ordered[0],
            "max_milli_minutes": ordered[-1],
            "stdev_milli_minutes": stdev,
            "coefficient_of_variation_bps": bps_of(stdev, mean),
            "range_milli_minutes": ordered[-1] - ordered[0],
        }
    )
    return result


def required_sample_size(
    mean_milli: int, stdev_milli: int, confidence: int = 95, precision_bps: int = 500
) -> int:
    """Readings needed for the mean to sit within ``precision_bps``."""
    require_int(mean_milli, "mean milli-minutes", 1, 100000000)
    require_int(stdev_milli, "stdev milli-minutes", 0, 100000000)
    require_int(precision_bps, "precision basis points", 1, 10000)
    if confidence not in _Z_MILLI:
        raise ValidationError(f"confidence must be one of 90, 95, 99: {confidence}")
    if stdev_milli == 0:
        return 1
    # n = (z_milli * stdev * 10000 / (1000 * precision_bps * mean))^2
    numerator = _Z_MILLI[confidence] * stdev_milli * 10
    denominator = precision_bps * mean_milli
    return max(1, ceil_div(numerator * numerator, denominator * denominator))


def earned_milli_minutes(standard_milli: int, units: int) -> int:
    require_int(standard_milli, "standard milli-minutes", 0, 100000000)
    require_int(units, "units", 0, 100000000)
    return standard_milli * units


def efficiency_bps(standard_milli: int, units: int, actual_minutes: int) -> int:
    """Earned standard minutes against actual minutes, in bps."""
    require_int(actual_minutes, "actual minutes", 1, 100000000)
    return bps_of(earned_milli_minutes(standard_milli, units), actual_minutes * 1000)


def labour_cost_cents(standard_milli: int, hourly_rate_cents: int, units: int = 1) -> int:
    """Standard labour cost in integer cents (USD), rounded half up."""
    require_int(hourly_rate_cents, "hourly rate cents", 0, 100000000)
    earned = earned_milli_minutes(standard_milli, units)
    return div_round(earned * hourly_rate_cents, 60 * 1000)
