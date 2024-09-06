"""Exact arithmetic and date rules shared by the franchise modules.

Money is USD integer cents and rates are basis points, as everywhere
else. The one rounding rule is :func:`linenloop.arithmetic.round_div`
(half away from zero, applied once at the final division); splits that
must sum to a total use cumulative rounding so no cent is created or
destroyed. Floats and bools are refused as money/rates at the boundary
via ``finance2_common.require_cents`` and :func:`require_bps_field`.
Nothing here defaults or clamps: a missing figure is a refusal.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta

from linenloop.arithmetic import ceil_div, round_div
from linenloop.errors import ValidationError
from linenloop.finance2_common import require_cents
from linenloop.validation import parse_date, parse_period, require_int

__all__ = [
    "add_months",
    "allocate_cumulative",
    "month_period",
    "nearest_rank",
    "overlaps",
    "require_bps_field",
    "require_cents",
    "require_days",
]


def require_bps_field(value: int, field: str, maximum: int = 10000) -> int:
    """A basis-point rate; bools and floats are not rates."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer basis points, not {type(value).__name__}")
    return require_int(value, field, 0, maximum)


def require_days(value: int, field: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer days, not {type(value).__name__}")
    return require_int(value, field, minimum, maximum)


def overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    """Inclusive date ranges overlap (both ends count as covered)."""
    return a_start <= b_end and b_start <= a_end


def month_period(period_start: str, period_end: str) -> tuple[date, date, int]:
    """A whole calendar month, exactly; partial months are refused.

    Royalty minimums are monthly, so a statement period that is not a
    calendar month would need an invented proration denominator. The
    agreement may cover only part of the month -- that proration is
    stated on the statement -- but the period itself is a month.
    """
    start, end = parse_period(period_start, period_end)
    days = calendar.monthrange(start.year, start.month)[1]
    if start.day != 1 or end != date(start.year, start.month, days):
        raise ValidationError(
            f"period must be a whole calendar month: {period_start}..{period_end}"
        )
    return start, end, days


def add_months(day: date, months: int) -> date:
    """``day`` shifted by whole months, clamped to the month's last day.

    The clamp is the calendar's, not a silent default: 31 Jan plus one
    month is 28/29 Feb because February has no 31st. Renewal terms are
    computed as ``add_months(start, term) - 1 day`` so a 12-month term
    starting 1 Jan ends 31 Dec.
    """
    require_int(months, "months", -1200, 1200)
    total = (day.year * 12 + day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def allocate_cumulative(total_cents: int, weights: list[int]) -> list[int]:
    """Split ``total_cents`` by positive integer weights, exactly.

    Cumulative rounding: share *i* is the rounded cumulative share of
    the first *i* weights less what earlier shares took, so the shares
    sum to the total to the cent however awkward the weights are.
    """
    require_cents(total_cents, "allocation total", minimum=0)
    if not weights:
        raise ValidationError("allocation needs at least one participant")
    for weight in weights:
        if isinstance(weight, bool) or not isinstance(weight, int) or weight <= 0:
            raise ValidationError(f"allocation weights must be positive integers: {weight!r}")
    whole = sum(weights)
    shares: list[int] = []
    taken = 0
    cumulative = 0
    for weight in weights:
        cumulative += weight
        target = round_div(total_cents * cumulative, whole)
        shares.append(target - taken)
        taken = target
    return shares


def nearest_rank(sorted_values: list[int], numerator: int, denominator: int) -> int:
    """Nearest-rank percentile of pre-sorted values, in exact integers.

    The value at rank ``ceil(p * n)`` (1-based). No interpolation: a
    quartile of cent amounts is a cent amount some plant actually
    reported, never a fractional figure between two plants.
    """
    if not sorted_values:
        raise ValidationError("percentile of an empty network is undefined")
    rank = max(1, ceil_div(numerator * len(sorted_values), denominator))
    return sorted_values[min(rank, len(sorted_values)) - 1]


def covered_days(period_start: date, period_end: date, term_start: date, term_end: date) -> int:
    """Days of the period the agreement term actually covers (may be 0)."""
    start = max(period_start, term_start)
    end = min(period_end, term_end)
    return max(0, (end - start).days + 1)


def parse_on(value: str, field: str) -> date:
    return parse_date(value, field)


def day_after(day: date) -> date:
    return day + timedelta(days=1)
