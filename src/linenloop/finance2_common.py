"""Exact arithmetic shared by the finance-II modules.

The ledger base stays USD integer cents. Everything this round adds
on top -- foreign-currency preparation amounts, gateway fees, revenue
splits -- is derived from those cents with rational arithmetic and
one stated rounding rule, never with floats: a float amount is
refused at the boundary rather than rounded into the books, because
``0.1`` has no exact cent value to round *from*.

Rounding rule, stated once: half-up, away from zero, applied exactly
once at the final division. Splits that must sum to a total use
cumulative rounding (each share is the rounded cumulative total less
the shares already taken), so no cent is created or destroyed.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from fractions import Fraction

from linenloop.errors import ValidationError
from linenloop.money import MAX_CENTS
from linenloop.validation import require_int

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_RATE_RE = re.compile(r"^[0-9]+(\.[0-9]+)?$")


def require_cents(value: int, field: str, minimum: int | None = None) -> int:
    """An integer cent amount; bools and floats are not money."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{field} must be integer cents, not {type(value).__name__}")
    if abs(value) > MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return require_int(value, field, minimum=minimum)


def require_currency_code(value: str, field: str = "currency") -> str:
    """A three-letter upper-case currency code, exactly as supplied.

    Lower-case is refused rather than normalised: two spellings of one
    currency in the books would split every per-currency total.
    """
    cleaned = value.strip()
    if not _CURRENCY_RE.match(cleaned):
        raise ValidationError(f"{field} must be a three-letter upper-case code: {value!r}")
    return cleaned


def parse_rate(text: str, field: str = "rate") -> Fraction:
    """Parse an FX rate (foreign units per 1 USD) as an exact fraction.

    Only a plain positive decimal string is accepted -- no exponent,
    no sign, no fraction bar -- and at most ten decimal places, so the
    stored numerator/denominator stay small enough to audit by eye.
    """
    cleaned = text.strip()
    if not _RATE_RE.match(cleaned):
        raise ValidationError(f"{field} must be a plain positive decimal: {text!r}")
    if "." in cleaned and len(cleaned.partition(".")[2]) > 10:
        raise ValidationError(f"{field} has more than ten decimal places: {text!r}")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValidationError(f"{field} is not a valid rate: {text!r}") from None
    if value <= 0:
        raise ValidationError(f"{field} must be positive: {text!r}")
    if value > Decimal(10**7):
        raise ValidationError(f"{field} is unreasonably large: {text!r}")
    return Fraction(value)


def rate_text(rate: Fraction) -> str:
    """Canonical decimal text for a rate fraction with a 2/5 denominator."""
    numerator, denominator = rate.numerator, rate.denominator
    places = 0
    while denominator % 2 == 0:
        denominator //= 2
        places += 1
    while denominator % 5 == 0:
        denominator //= 5
        places += 1
    if denominator != 1:  # pragma: no cover - parse_rate only makes 2/5 denominators
        raise ValidationError("rate has no finite decimal form")
    scaled = numerator * (10**places) // rate.denominator
    digits = str(scaled).rjust(places + 1, "0")
    if places == 0:
        return digits
    whole, fraction = digits[:-places], digits[-places:].rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def round_half_up(value: Fraction) -> int:
    """Round a fraction to an integer, halves away from zero."""
    if value >= 0:
        return (value.numerator * 2 + value.denominator) // (2 * value.denominator)
    return -round_half_up(-value)


def usd_cents_to_minor(usd_cents: int, rate: Fraction, minor_exponent: int) -> int:
    """Foreign minor units for a USD cent amount at ``rate``.

    ``minor = cents / 100 * rate * 10**exponent``, rounded half-up
    once. A zero-exponent currency therefore rounds to whole units
    and a three-exponent currency keeps thousandths; neither is
    silently treated as cents.
    """
    require_cents(usd_cents, "usd amount")
    require_int(minor_exponent, "minor exponent", 0, 3)
    exact = Fraction(usd_cents, 100) * rate * (10**minor_exponent)
    return round_half_up(exact)


def minor_to_usd_cents(minor: int, rate: Fraction, minor_exponent: int) -> int:
    """USD cents for foreign minor units: the exact inverse direction."""
    if isinstance(minor, bool) or not isinstance(minor, int):
        raise ValidationError("foreign amount must be integer minor units")
    require_int(minor_exponent, "minor exponent", 0, 3)
    exact = Fraction(minor, 10**minor_exponent) / rate * 100
    return round_half_up(exact)


def parse_minor(text: str, minor_exponent: int, field: str = "amount") -> int:
    """Parse a decimal string into minor units at ``minor_exponent``.

    Fractional minor units are refused, mirroring ``money.parse_cents``
    for exponent 2: ``"1.234"`` is not an amount in a two-decimal
    currency, however close it looks.
    """
    require_int(minor_exponent, "minor exponent", 0, 3)
    cleaned = text.strip()
    if not cleaned:
        raise ValidationError(f"{field} must not be blank")
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        raise ValidationError(f"{field} is not a valid amount: {text!r}") from None
    if not value.is_finite():
        raise ValidationError(f"{field} is not a valid amount: {text!r}")
    scaled = value * (10**minor_exponent)
    if scaled != scaled.to_integral_value():
        raise ValidationError(f"{field} has fractional minor units: {text!r}")
    result = int(scaled)
    if abs(result) > MAX_CENTS:
        raise ValidationError(f"{field} is unreasonably large: {text!r}")
    return result


def format_minor(minor: int, minor_exponent: int) -> str:
    """Format minor units as a plain decimal string at the exponent."""
    require_int(minor_exponent, "minor exponent", 0, 3)
    sign = "-" if minor < 0 else ""
    whole, fraction = divmod(abs(minor), 10**minor_exponent)
    if minor_exponent == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{fraction:0{minor_exponent}d}"


def fee_cents(gross_cents: int, fee_bps: int) -> int:
    """Expected gateway fee: basis points of gross, half-up once."""
    require_cents(gross_cents, "gross amount", minimum=0)
    require_int(fee_bps, "fee basis points", 0, 10000)
    return round_half_up(Fraction(gross_cents * fee_bps, 10000))


def cumulative_shares(total_cents: int, weights: list[int]) -> list[int]:
    """Split ``total_cents`` by integer weights, summing exactly.

    Each share is the half-up rounded cumulative proportion less the
    shares already allocated, so the final share absorbs the rounding
    residue and the shares always sum to the total -- the property
    revenue schedules reconcile on.
    """
    require_cents(total_cents, "total")
    if not weights or any(weight <= 0 for weight in weights):
        raise ValidationError("weights must be positive integers")
    weight_total = sum(weights)
    shares: list[int] = []
    allocated = 0
    seen = 0
    for weight in weights:
        seen += weight
        cumulative = round_half_up(Fraction(total_cents * seen, weight_total))
        shares.append(cumulative - allocated)
        allocated = cumulative
    return shares


def month_bounds(day: date) -> tuple[date, date]:
    """First and last day of ``day``'s calendar month."""
    first = day.replace(day=1)
    if first.month == 12:
        next_first = first.replace(year=first.year + 1, month=1)
    else:
        next_first = first.replace(month=first.month + 1)
    return first, date.fromordinal(next_first.toordinal() - 1)


def add_months(day: date, months: int) -> date:
    """``day`` shifted by whole months, clamped to the month's last day."""
    index = (day.year * 12 + day.month - 1) + months
    year, month = divmod(index, 12)
    first = date(year, month + 1, 1)
    _, last = month_bounds(first)
    return date(year, month + 1, min(day.day, last.day))
