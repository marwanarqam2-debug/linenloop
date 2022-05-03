"""Input validation shared by the domain modules.

Validators raise :class:`~linenloop.errors.ValidationError` with a message
that names the field, and return the cleaned value. Nothing here silently
clamps, defaults, or skips: bad input fails loudly at the boundary.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime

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


def require_int(
    value: int, field: str, minimum: int | None = None, maximum: int | None = None
) -> int:
    if minimum is not None and value < minimum:
        raise ValidationError(f"{field} must be at least {minimum}: {value}")
    if maximum is not None and value > maximum:
        raise ValidationError(f"{field} must be at most {maximum}: {value}")
    return value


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


def parse_moment(value: str, field: str = "datetime") -> datetime:
    """An ISO datetime (``YYYY-MM-DDTHH:MM``), refused loudly otherwise."""
    try:
        return datetime.fromisoformat(value.strip())
    except ValueError:
        raise ValidationError(
            f"{field} must be an ISO datetime (YYYY-MM-DDTHH:MM): {value!r}"
        ) from None
