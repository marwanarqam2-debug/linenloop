"""Money handling: USD cents as integers, parsed exactly.

Amounts enter the system as decimal strings (``"1.85"``) and are stored and
computed as integer cents. Fractional cents are refused rather than rounded,
because silently rounding a price changes what a customer is charged.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from linenloop.errors import ValidationError

MAX_CENTS = 10**15


def parse_cents(text: str, field: str = "amount") -> int:
    """Parse a decimal money string into integer cents, exactly."""
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError(f"{field} must not be blank")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValidationError(f"{field} is not a valid amount: {text!r}") from None
    if not value.is_finite():
        raise ValidationError(f"{field} is not a valid amount: {text!r}")
    cents = value * 100
    if cents != cents.to_integral_value():
        raise ValidationError(f"{field} has fractional cents: {text!r}")
    result = int(cents)
    if abs(result) > MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {text!r}")
    return result


def format_cents(cents: int) -> str:
    """Format integer cents as a plain decimal string, e.g. ``-12.05``."""
    sign = "-" if cents < 0 else ""
    whole, fraction = divmod(abs(cents), 100)
    return f"{sign}{whole}.{fraction:02d}"


def tax_cents(subtotal_cents: int, rate_basis_points: int) -> int:
    """Tax on a subtotal at a rate in basis points, rounded half-up.

    Half-up (rather than banker's rounding) matches how invoices are
    conventionally presented to customers, and is applied once on the
    subtotal rather than per line so lines always sum to the invoice.
    """
    if rate_basis_points < 0:
        raise ValidationError("tax rate must not be negative")
    numerator = subtotal_cents * rate_basis_points
    if numerator >= 0:
        return (numerator + 5000) // 10000
    return -((-numerator + 5000) // 10000)


def split_cents(total_cents: int, parts: int) -> list[int]:
    """Split an amount into ``parts`` shares that sum exactly to the total.

    The remainder is distributed one cent at a time to the earliest shares,
    so no cent is created or destroyed by the split.
    """
    if parts <= 0:
        raise ValidationError("parts must be positive")
    base, remainder = divmod(total_cents, parts)
    return [base + 1 if index < remainder else base for index in range(parts)]


def labour_cents(minutes: int, rate_cents_per_hour: int) -> int:
    """Labour cost rounded half up; fractional cents never enter the books."""
    return (minutes * rate_cents_per_hour + 30) // 60
