"""Shared production-engineering vocabulary and integer arithmetic.

Soil class is the dimension the wash programme alone does not carry:
the same programme after an infectious load needs a rinse-down that
the same programme after a light load does not, and sequencing,
changeovers and tunnel loading all key off it. Ratios are basis
points and times are milli-minutes or whole seconds/minutes, so every
figure in this round is exact integer arithmetic with one stated
rounding rule (half up) instead of float drift.
"""

from __future__ import annotations

from linenloop.errors import ValidationError
from linenloop.validation import require_code, require_int

SOIL_CLASSES = ("light", "medium", "heavy", "infectious")
SOIL_RANK = {name: rank for rank, name in enumerate(SOIL_CLASSES)}


def div_round(numerator: int, denominator: int) -> int:
    """Integer division rounding half up (inputs are non-negative)."""
    if denominator <= 0:
        raise ValidationError("division by a non-positive denominator")
    if numerator < 0:
        raise ValidationError("production arithmetic is non-negative")
    return (2 * numerator + denominator) // (2 * denominator)


def ceil_div(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        raise ValidationError("division by a non-positive denominator")
    return -(-numerator // denominator)


def bps_of(part: int, whole: int) -> int:
    """``part / whole`` in basis points; an empty whole reads as zero."""
    if whole <= 0:
        return 0
    return div_round(part * 10000, whole)


def require_bps(value: int, field: str, maximum: int = 10000) -> int:
    return require_int(value, field, 0, maximum)


def parse_int_list(text: str, field: str) -> tuple[int, ...]:
    """Parse ``60,90,120`` into ints; blanks and junk fail loudly."""
    values: list[int] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        try:
            values.append(int(token))
        except ValueError:
            raise ValidationError(f"{field} entries must be integers: {part!r}") from None
    if not values:
        raise ValidationError(f"{field} must name at least one value")
    return tuple(values)


def parse_code_list(text: str, field: str) -> tuple[str, ...]:
    """Parse ``A,B,C`` into validated codes, duplicates refused."""
    codes: list[str] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            continue
        code = require_code(token, field)
        if code in codes:
            raise ValidationError(f"{field} names {code} twice")
        codes.append(code)
    return tuple(codes)


def seconds_to_milli_minutes(text: str, field: str = "observed seconds") -> int:
    """Parse a decimal-seconds string exactly into milli-minutes."""
    cleaned = text.strip()
    whole, dot, fraction = cleaned.partition(".")
    if not whole.isdigit() or (dot and not fraction.isdigit()) or len(fraction) > 3:
        raise ValidationError(f"{field} must be decimal seconds: {text!r}")
    milli_seconds = int(whole) * 1000 + int((fraction + "000")[:3])
    if milli_seconds <= 0:
        raise ValidationError(f"{field} must be positive: {text!r}")
    # milli-minutes = milli-seconds / 60, rounded half up.
    return div_round(milli_seconds, 60)
