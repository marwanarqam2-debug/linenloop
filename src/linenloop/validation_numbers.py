"""Numeric validation: integers, cents, counts and basis points.

Split from :mod:`linenloop.validation` (text, choices, dates) at
the seam between words and numbers; ``validation`` re-exports
these names, so domain modules keep one import. Checkers are
bound once per vertical with its ledger bound and defaults, then
called like the plain validators: bad input fails loudly with a
typed error naming the field, never a silent clamp.
"""

from __future__ import annotations

from typing import Protocol

from linenloop.errors import ValidationError


def require_int(
    value: int, field: str, minimum: int | None = None, maximum: int | None = None
) -> int:
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field} must be at least {minimum}: {value}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} must be at most {maximum}: {value}")
    return value


def require_strict_int(
    value: int,
    field: str,
    minimum: int | None = None,
    maximum: int | None = None,
    noun: str = "whole number",
) -> int:
    """An int that is really an int: bool/float/str refused, not coerced.

    Every vertical re-derived this boundary check; it lives here once.
    ``noun`` keeps each caller's established error wording.
    """
    if type(value) is not int:
        raise ValidationError(f"{field} must be a {noun}: {value!r}")
    return require_int(value, field, minimum, maximum)


def require_cents_amount(
    value: int,
    field: str,
    minimum: int | None = None,
    maximum: int | None = None,
    ledger_bound: int | None = None,
) -> int:
    """Strict integer USD cents; fractional cents never enter.

    ``ledger_bound`` additionally refuses amounts beyond the ledger's
    representable range, with its established wording.
    """
    if type(value) is not int:
        raise ValidationError(f"{field} must be integer cents: {value!r}")
    if ledger_bound is not None and abs(value) > ledger_bound:
        raise ValidationError(f"{field} is unreasonably large: {value}")
    return require_int(value, field, minimum, maximum)


class CentsChecker(Protocol):
    """A vertical's bound ``require_cents`` (see :func:`cents_checker`)."""

    def __call__(self, value: int, field: str, minimum: int | None = ...) -> int: ...


def cents_checker(ledger_bound: int | None, default_minimum: int | None = None) -> CentsChecker:
    """Bind a vertical's ledger bound into its ``require_cents``.

    Each vertical re-declared the same delegation to
    :func:`require_cents_amount` with its own bound and default
    minimum; the bound is the only real input.
    """

    def require_cents(value: int, field: str, minimum: int | None = default_minimum) -> int:
        return require_cents_amount(value, field, minimum, ledger_bound=ledger_bound)

    return require_cents


class CountChecker(Protocol):
    """A vertical's bound ``require_count`` (see :func:`count_checker`)."""

    def __call__(self, value: int, field: str, minimum: int = ..., maximum: int = ...) -> int: ...


def count_checker(
    default_minimum: int = 0, default_maximum: int = 1_000_000, noun: str = "whole number"
) -> CountChecker:
    """Bind a vertical's count bounds into its ``require_count``.

    The bounds and the error noun are the only real inputs; the
    strict-int boundary itself lives in :func:`require_strict_int`.
    """

    def require_count(
        value: int, field: str, minimum: int = default_minimum, maximum: int = default_maximum
    ) -> int:
        return require_strict_int(value, field, minimum, maximum, noun=noun)

    return require_count


class BpsChecker(Protocol):
    """A vertical's bound ``require_bps`` (see :func:`bps_checker`)."""

    def __call__(self, value: int, field: str, maximum: int = ...) -> int: ...


def bps_checker(default_maximum: int = 10_000, noun: str = "whole number") -> BpsChecker:
    """Bind a vertical's basis-point cap into its ``require_bps``."""

    def require_bps(value: int, field: str, maximum: int = default_maximum) -> int:
        return require_strict_int(value, field, 0, maximum, noun=noun)

    return require_bps
