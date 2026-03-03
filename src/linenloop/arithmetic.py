"""Exact integer arithmetic shared by every domain round.

Ratios are basis points and quantities are integer units (cents,
milli-kWh, milli-minutes), so divisions must state one rounding rule
and never drift between the module that prices a thing and the module
that reports on it. Rounding is half away from zero, applied once at
the final division. Domain commons modules keep their speakable
aliases (``bps_of``, ``share_bps``) but delegate here, so the rule
lives in exactly one place.
"""

from __future__ import annotations

from fractions import Fraction

from linenloop.errors import ValidationError
from linenloop.validation import require_int

BPS_WHOLE = 10000


def round_div(numerator: int, denominator: int) -> int:
    """``numerator / denominator`` rounded half away from zero."""
    if denominator <= 0:
        raise ValidationError(f"divisor must be positive: {denominator}")
    if numerator >= 0:
        return (2 * numerator + denominator) // (2 * denominator)
    return -round_div(-numerator, denominator)


def div_round(numerator: int, denominator: int, domain: str) -> int:
    """Half-up division for domains whose quantities are non-negative.

    The domain name stays in the refusal so an operator reading the
    error knows which model's invariant was violated.
    """
    if denominator <= 0:
        raise ValidationError("division by a non-positive denominator")
    if numerator < 0:
        raise ValidationError(f"{domain} arithmetic is non-negative")
    return round_div(numerator, denominator)


def ceil_div(numerator: int, denominator: int) -> int:
    """Ceiling division; the divisor must be positive."""
    if denominator <= 0:
        raise ValidationError(f"divisor must be positive: {denominator}")
    return -(-numerator // denominator)


def ratio_bps(part: int, whole: int) -> int:
    """``part / whole`` in basis points; an empty whole reads as zero.

    Signed: a negative part is a genuine negative share (a measured
    rate worse than baseline), not invalid input.
    """
    if whole <= 0:
        return 0
    return round_div(part * BPS_WHOLE, whole)


def bps_amount(amount: int, bps: int) -> int:
    """Basis-point share of an integer amount, rounded half away from zero."""
    return round_div(amount * bps, BPS_WHOLE)


def bps_share(amount_cents: int, bps: int) -> int:
    """Basis-point share of cents, rounded once, half away from zero.

    The bps value itself is range-checked first, so a share above
    100% is refused rather than silently computed.
    """
    require_int(bps, "basis points", 0, BPS_WHOLE)
    return bps_amount(amount_cents, bps)


def require_bps(value: int, field: str, maximum: int = BPS_WHOLE) -> int:
    """Validate a basis-point value within ``0..maximum``."""
    return require_int(value, field, 0, maximum)


def reprice_cents(cents: int, applied_bps: int) -> int:
    """Cents moved by a bps change, rounded half-up, never negative."""
    return max(0, (cents * (10000 + applied_bps) + 5000) // 10000)


def round_fraction(value: Fraction) -> int:
    """Round an exact fraction to an integer, halves away from zero.

    Intermediate economics stay as fractions so components sum to
    the total they were derived from; this is the one presentation
    rounding, shared instead of re-derived per vertical.
    """
    return round_div(value.numerator, value.denominator)


def grade_for_bps(score_bps: int) -> str:
    """Letter grade bands for a basis-point score (A/B/C/D)."""
    if score_bps >= 9000:
        return "A"
    if score_bps >= 8000:
        return "B"
    if score_bps >= 7000:
        return "C"
    return "D"
