"""Localisation formatting: pure functions over a locale profile.

A profile is plain data -- date pattern, grouping and decimal
separators, week start, timezone name, time format -- and these
functions render values with it. They are pure: no database, no
system locale, no timezone conversion (the timezone name is stored
and reported, never applied, because stored moments are UTC and
silently shifting them at render time would corrupt comparisons).
UI text stays English; only the shape of dates and numbers changes.
Money stays USD integer cents, spelled ``USD 1,234.56`` in the
profile's separators.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError

DATE_PATTERNS = ("YYYY-MM-DD", "DD/MM/YYYY", "MM/DD/YYYY", "DD.MM.YYYY", "D MMM YYYY")
SEPARATORS = (",", ".", " ", "'")
WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIME_FORMATS = ("24h", "12h")
_MONTHS = (
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
)
_TIMEZONE_RE = re.compile(r"^(UTC|[A-Za-z]+(?:/[A-Za-z0-9_+-]+)+)$")

DEFAULT_PROFILE: dict[str, Any] = {
    "code": "",
    "name": "Default",
    "date_pattern": "YYYY-MM-DD",
    "grouping_separator": ",",
    "decimal_separator": ".",
    "week_start": 0,
    "timezone_name": "UTC",
    "time_format": "24h",
    "status": "active",
}


def validate_profile_fields(fields: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a profile's fields as a set; return them cleaned.

    Grouping and decimal separators must differ: ``1.234.56`` cannot
    be read back, and a profile that renders ambiguous numbers is
    worse than no profile.
    """
    cleaned: dict[str, Any] = {
        "date_pattern": _require_pattern(str(fields["date_pattern"])),
        "grouping_separator": _require_separator(
            str(fields["grouping_separator"]), "grouping separator"
        ),
        "decimal_separator": _require_separator(
            str(fields["decimal_separator"]), "decimal separator"
        ),
        "week_start": _require_week_start(fields["week_start"]),
        "timezone_name": require_timezone_name(str(fields["timezone_name"])),
        "time_format": v.require_choice(str(fields["time_format"]), TIME_FORMATS, "time format"),
    }
    if cleaned["grouping_separator"] == cleaned["decimal_separator"]:
        raise ValidationError("grouping and decimal separators must differ")
    return cleaned


def _require_pattern(value: str) -> str:
    # Patterns are case-significant (YYYY vs yyyy would mean different
    # things), so the shared lower-casing choice validator cannot be
    # used; match case-insensitively and store the canonical spelling.
    for pattern in DATE_PATTERNS:
        if value.strip().lower() == pattern.lower():
            return pattern
    raise ValidationError(f"date pattern must be one of {', '.join(DATE_PATTERNS)}: {value!r}")


def _require_separator(value: str, field: str) -> str:
    # A space separator arrives as " " and must not be stripped away.
    if value not in SEPARATORS:
        raise ValidationError(f"{field} must be one of comma, dot, space or apostrophe: {value!r}")
    return value


def _require_week_start(value: Any) -> int:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in WEEKDAYS:
            return WEEKDAYS.index(lowered)
        try:
            value = int(lowered)
        except ValueError:
            raise ValidationError(f"week start must be mon..sun or 0-6: {value!r}") from None
    return v.require_int(int(value), "week start", 0, 6)


def require_timezone_name(value: str) -> str:
    """An IANA-style name stored as data; never resolved or applied."""
    cleaned = value.strip()
    if not _TIMEZONE_RE.match(cleaned):
        raise ValidationError(f"timezone name must look like UTC or Area/City: {value!r}")
    return cleaned


def week_start_name(profile: Mapping[str, Any]) -> str:
    return WEEKDAYS[int(profile["week_start"])]


def format_date(value: date | str, profile: Mapping[str, Any]) -> str:
    """Render a date in the profile's pattern."""
    day = v.parse_date(value) if isinstance(value, str) else value
    pattern = str(profile["date_pattern"])
    if pattern == "YYYY-MM-DD":
        return f"{day.year:04d}-{day.month:02d}-{day.day:02d}"
    if pattern == "DD/MM/YYYY":
        return f"{day.day:02d}/{day.month:02d}/{day.year:04d}"
    if pattern == "MM/DD/YYYY":
        return f"{day.month:02d}/{day.day:02d}/{day.year:04d}"
    if pattern == "DD.MM.YYYY":
        return f"{day.day:02d}.{day.month:02d}.{day.year:04d}"
    if pattern == "D MMM YYYY":
        return f"{day.day} {_MONTHS[day.month - 1]} {day.year:04d}"
    raise ValidationError(f"unknown date pattern: {pattern!r}")


def format_time(value: datetime | str, profile: Mapping[str, Any]) -> str:
    moment = v.parse_moment(value, "time") if isinstance(value, str) else value
    if str(profile["time_format"]) == "12h":
        suffix = "am" if moment.hour < 12 else "pm"
        hour = moment.hour % 12 or 12
        return f"{hour}:{moment.minute:02d} {suffix}"
    return f"{moment.hour:02d}:{moment.minute:02d}"


def format_datetime(value: datetime | str, profile: Mapping[str, Any]) -> str:
    moment = v.parse_moment(value) if isinstance(value, str) else value
    return f"{format_date(moment.date(), profile)} {format_time(moment, profile)}"


def _group_digits(digits: str, separator: str) -> str:
    groups: list[str] = []
    while len(digits) > 3:
        groups.append(digits[-3:])
        digits = digits[:-3]
    groups.append(digits)
    return separator.join(reversed(groups))


def format_number(value: int | Decimal | str, profile: Mapping[str, Any], decimals: int = 0) -> str:
    """Group thousands and place the decimal separator per profile.

    Rounding is half-up at the requested decimals, matching invoice
    presentation; the input is never a float, so binary noise cannot
    leak into a rendered figure.
    """
    v.require_int(decimals, "decimals", 0, 10)
    try:
        number = value if isinstance(value, Decimal) else Decimal(str(value))
    except InvalidOperation:
        raise ValidationError(f"not a number: {value!r}") from None
    if not number.is_finite():
        raise ValidationError(f"not a finite number: {value!r}")
    quantum = Decimal(1).scaleb(-decimals)
    rounded = number.quantize(quantum, rounding=ROUND_HALF_UP)
    sign = "-" if rounded < 0 else ""
    whole, _, fraction = f"{abs(rounded):f}".partition(".")
    grouped = _group_digits(whole, str(profile["grouping_separator"]))
    if decimals == 0:
        return f"{sign}{grouped}"
    fraction = (fraction + "0" * decimals)[:decimals]
    return f"{sign}{grouped}{profile['decimal_separator']}{fraction}"


def format_money(cents: int, profile: Mapping[str, Any]) -> str:
    """USD integer cents in the profile's separators: ``USD 1,234.56``."""
    sign = "-" if cents < 0 else ""
    amount = format_number(Decimal(abs(cents)) / 100, profile, decimals=2)
    return f"{sign}USD {amount}"


def format_percent(basis_points: int, profile: Mapping[str, Any], decimals: int = 2) -> str:
    """Basis points as a percentage: 1234 bps renders ``12.34%``."""
    rendered = format_number(Decimal(basis_points) / 100, profile, decimals=decimals)
    return f"{rendered}%"


def week_start_of(value: date | str, profile: Mapping[str, Any]) -> date:
    """The date the profile's week containing ``value`` starts on."""
    day = v.parse_date(value) if isinstance(value, str) else value
    offset = (day.weekday() - int(profile["week_start"])) % 7
    return day - timedelta(days=offset)


def format_preview(
    profile: Mapping[str, Any],
    on: str = "2027-01-05",
    cents: int = 123456,
    basis_points: int = 1234,
) -> dict[str, Any]:
    """Sample renderings of one profile, for choosing between them."""
    day = v.parse_date(on, "preview date")
    return {
        "code": profile.get("code", ""),
        "date": format_date(day, profile),
        "datetime": format_datetime(f"{day.isoformat()}T13:05", profile),
        "number": format_number(1234567, profile),
        "decimal": format_number("1234.5", profile, decimals=2),
        "money": format_money(cents, profile),
        "percent": format_percent(basis_points, profile),
        "week_start": week_start_name(profile),
        "week_starting": format_date(week_start_of(day, profile), profile),
        "timezone_name": profile["timezone_name"],
    }
