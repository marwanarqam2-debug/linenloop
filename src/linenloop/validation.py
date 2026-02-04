"""Input validation shared by the domain modules.

Validators raise :class:`~linenloop.errors.ValidationError` with a message
that names the field, and return the cleaned value. Nothing here silently
clamps, defaults, or skips: bad input fails loudly at the boundary.
"""

from __future__ import annotations

import calendar
import math
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from typing import Protocol

from linenloop.errors import ValidationError

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def require_text(value: str, field: str, max_length: int = 200) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValidationError(f"{field} must not be blank")
    if len(cleaned) > max_length:
        raise ValidationError(f"{field} must be at most {max_length} characters")
    return cleaned


def optional_text(value: str | None, field: str, max_length: int = 500) -> str:
    if value is None:
        return ""
    cleaned = value.strip()
    if len(cleaned) > max_length:
        raise ValidationError(f"{field} must be at most {max_length} characters")
    return cleaned


def require_code(value: str, field: str = "code") -> str:
    cleaned = value.strip()
    if not _CODE_RE.match(cleaned):
        raise ValidationError(
            f"{field} must start with a letter or digit and contain only "
            f"letters, digits, '.', '_' or '-': {value!r}"
        )
    return cleaned


def require_email(value: str, field: str = "email") -> str:
    cleaned = value.strip()
    if cleaned and not _EMAIL_RE.match(cleaned):
        raise ValidationError(f"{field} is not a valid email address: {value!r}")
    return cleaned


def require_choice(value: str, choices: tuple[str, ...], field: str) -> str:
    cleaned = value.strip().lower()
    if cleaned not in choices:
        allowed = ", ".join(choices)
        raise ValidationError(f"{field} must be one of {allowed}: {value!r}")
    return cleaned


def require_billing_period(
    code: str, period_start: str, period_end: str, tax_rate_bps: int
) -> tuple[str, date, date]:
    """Validated invoice/run header: code, period bounds, tax rate."""
    checked = require_code(code)
    start, end = parse_period(period_start, period_end)
    require_int(tax_rate_bps, "tax rate basis points", 0, 10000)
    return checked, start, end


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


def add_days(day: date, days: int) -> date:
    """Shift a calendar day; the one day-arithmetic shape."""
    return day + timedelta(days=days)


def date_text(day: date) -> str:
    """ISO text for a calendar day (the stored form)."""
    return day.isoformat()


def parse_date(value: str, field: str = "date") -> date:
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(f"{field} must be an ISO date (YYYY-MM-DD): {value!r}") from None


def parse_weekdays(value: str, field: str = "weekdays") -> tuple[int, ...]:
    """Parse weekday names/numbers (``mon,wed,fri`` or ``0,2,4``) to 0-6."""
    names = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
    days: list[int] = []
    for part in value.split(","):
        token = part.strip().lower()
        if not token:
            continue
        if token in names:
            day = names[token]
        elif token.isdigit() and 0 <= int(token) <= 6:
            day = int(token)
        else:
            raise ValidationError(f"{field} has an unknown weekday: {part!r}")
        if day not in days:
            days.append(day)
    if not days:
        raise ValidationError(f"{field} must name at least one weekday")
    return tuple(sorted(days))


def format_weekdays(days: tuple[int, ...]) -> str:
    names = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
    return ",".join(names[day] for day in days)


_TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def require_time(value: str, field: str = "time") -> str:
    """A 24-hour ``HH:MM`` wall-clock time, stored exactly as entered."""
    cleaned = value.strip()
    if not _TIME_RE.match(cleaned):
        raise ValidationError(f"{field} must be a 24-hour time (HH:MM): {value!r}")
    return cleaned


def require_coordinate(value: float, field: str, minimum: float, maximum: float) -> float:
    if not math.isfinite(value):
        raise ValidationError(f"{field} must be a finite number: {value!r}")
    if value < minimum or value > maximum:
        raise ValidationError(f"{field} must be between {minimum} and {maximum}: {value}")
    return value


def require_coordinates(
    latitude: float | None, longitude: float | None
) -> tuple[float | None, float | None]:
    """A validated (lat, lon) pair, or (None, None); half a pair fails."""
    if (latitude is None) != (longitude is None):
        raise ValidationError("coordinates need both latitude and longitude, or neither")
    if latitude is None or longitude is None:
        return None, None
    return (
        require_coordinate(latitude, "latitude", -90.0, 90.0),
        require_coordinate(longitude, "longitude", -180.0, 180.0),
    )


def parse_moment(value: str, field: str = "datetime") -> datetime:
    """An ISO datetime (``YYYY-MM-DDTHH:MM``), refused loudly otherwise."""
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO datetime (YYYY-MM-DDTHH:MM): {value!r}"
        ) from None


def moment_text(moment: datetime) -> str:
    """Stored form of an operator-entered moment: ISO to the minute."""
    return moment.isoformat(timespec="minutes")


def naive_utc(moment: datetime) -> datetime:
    """UTC-naive form of a moment.

    Stored timestamps mix aware ``utc_now()`` values with naive
    operator-entered moments; arithmetic must normalise first or
    subtraction raises instead of answering.
    """
    if moment.tzinfo is not None:
        return moment.astimezone(timezone.utc).replace(tzinfo=None)
    return moment


def parse_period(period_start: str, period_end: str) -> tuple[date, date]:
    """An inclusive reporting period; reversed periods fail loudly."""
    start = parse_date(period_start, "period start")
    end = parse_date(period_end, "period end")
    if end < start:
        raise ValidationError("period end must not be before period start")
    return start, end


def within_expiry_window(
    rows: Sequence[Mapping[str, object]], as_of: date, within_days: int
) -> list[dict[str, object]]:
    """Rows whose ``expires_on`` falls in the window, with days left.

    Already-expired rows stay in: an expiry report that hides the most
    overdue credential because it passed yesterday is worse than none.
    """
    require_int(within_days, "within days", 0, 3650)
    horizon = as_of + timedelta(days=within_days)
    result: list[dict[str, object]] = []
    for row in rows:
        expires = date.fromisoformat(str(row["expires_on"]))
        if expires <= horizon:
            result.append({**row, "days_left": (expires - as_of).days})
    return result


def check_listing(
    limit: int, status: str | None = None, statuses: tuple[str, ...] = ()
) -> str | None:
    """Validate a list call's limit and optional status filter together.

    Every list function owes the same two checks; one home for them
    means the limit bounds and status handling cannot drift per entity.
    Returns the cleaned status (or ``None`` for no filter).
    """
    require_int(limit, "limit", 1, 10000)
    if status is None:
        return None
    return require_choice(status, statuses, "status")


def add_months(day: date, months: int) -> date:
    """``day`` shifted by whole months, clamped to the month's last day.

    The clamp is the calendar's, not a silent default: 31 Jan plus
    one month is 28/29 Feb because February has no 31st. Terms are
    computed as ``add_months(start, term) - 1 day`` so a 12-month
    term starting 1 Jan ends 31 Dec.
    """
    require_int(months, "months", -1200, 1200)
    total = (day.year * 12 + day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def effective_range(effective_from: str, effective_to: str | None) -> tuple[date, date | None]:
    """Validate an effective-dated range; blank end means open-ended."""
    start = parse_date(effective_from, "effective from")
    if effective_to is None or not effective_to.strip():
        return start, None
    end = parse_date(effective_to, "effective to")
    if end < start:
        raise ValidationError("effective to must not be before effective from")
    return start, end


def ranges_overlap(a_from: date, a_to: date | None, b_from: str, b_to: str | None) -> bool:
    """Inclusive date-range overlap; an open end reaches forever."""
    other_from = date.fromisoformat(b_from)
    other_to = date.fromisoformat(b_to) if b_to else date.max
    return a_from <= other_to and other_from <= (a_to or date.max)
