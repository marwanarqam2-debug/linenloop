"""Cron-like schedules: parsing, validation, due computation.

Five fields (minute hour day-of-month month day-of-week), UTC,
naive like every other timestamp in the system. The grammar is the
familiar subset operators actually use -- ``*``, ``*/n``, ``a``,
``a-b``, ``a-b/n``, comma lists, month/weekday names, and the
``@hourly``/``@daily``/``@weekly``/``@monthly`` aliases -- and
everything else (``L``, ``#``, ``?``, seconds fields, timezones) is
refused rather than half-supported.

Day-of-month/day-of-week follow standard cron: when both are
restricted, a day matches if *either* matches. That surprises
people exactly once; it is documented here, in the operator guide,
and pinned by tests, because silently choosing AND would make
schedules copied from a crontab fire on different days.

This engine complements ``report_schedule`` (cadence-based report
files) and the outbox/webhook retry loops (delivery attempts): it
is the general-purpose "run this declared handler at these times"
mechanism those two deliberately are not.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from linenloop.errors import ValidationError

ALIASES: dict[str, str] = {
    "@hourly": "0 * * * *",
    "@daily": "0 0 * * *",
    "@weekly": "0 0 * * 0",
    "@monthly": "0 0 1 * *",
}
_MONTH_NAMES = {
    name: index + 1
    for index, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
    )
}
_WEEKDAY_NAMES = {
    name: index for index, name in enumerate(("sun", "mon", "tue", "wed", "thu", "fri", "sat"))
}
# field name, minimum, maximum, names
_FIELDS: tuple[tuple[str, int, int, dict[str, int]], ...] = (
    ("minute", 0, 59, {}),
    ("hour", 0, 23, {}),
    ("day of month", 1, 31, {}),
    ("month", 1, 12, _MONTH_NAMES),
    ("day of week", 0, 7, _WEEKDAY_NAMES),
)
MAX_OCCURRENCES = 1000


@dataclass(frozen=True)
class CronSchedule:
    """A parsed schedule: the value set each field allows."""

    expression: str
    minutes: frozenset[int]
    hours: frozenset[int]
    days_of_month: frozenset[int]
    months: frozenset[int]
    days_of_week: frozenset[int]  # 0 = Sunday .. 6 = Saturday
    dom_restricted: bool
    dow_restricted: bool

    def matches(self, moment: datetime) -> bool:
        if moment.minute not in self.minutes or moment.hour not in self.hours:
            return False
        if moment.month not in self.months:
            return False
        return self._day_matches(moment)

    def _day_matches(self, moment: datetime) -> bool:
        dom = moment.day in self.days_of_month
        # Python: Monday=0..Sunday=6. Cron: Sunday=0..Saturday=6.
        dow = (moment.weekday() + 1) % 7 in self.days_of_week
        if self.dom_restricted and self.dow_restricted:
            return dom or dow
        if self.dom_restricted:
            return dom
        if self.dow_restricted:
            return dow
        return True


def _field_value(token: str, names: dict[str, int], field: str) -> int:
    lowered = token.strip().lower()
    if lowered in names:
        return names[lowered]
    if not lowered.isdigit():
        raise ValidationError(f"schedule {field} value is not a number: {token!r}")
    return int(lowered)


def _parse_field(
    text: str, field: str, minimum: int, maximum: int, names: dict[str, int]
) -> frozenset[int]:
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValidationError(f"schedule {field} has an empty list entry")
        base, slash, step_text = part.partition("/")
        step = 1
        if slash:
            if not step_text.isdigit() or int(step_text) < 1:
                raise ValidationError(f"schedule {field} step must be a positive number: {part!r}")
            step = int(step_text)
        if base == "*":
            start, end = minimum, maximum
        elif "-" in base:
            low, _, high = base.partition("-")
            start = _field_value(low, names, field)
            end = _field_value(high, names, field)
            if start > end:
                raise ValidationError(f"schedule {field} range is reversed: {part!r}")
        else:
            start = end = _field_value(base, names, field)
            if slash:
                # "2/5" in some crons means 2-max/5; refuse the
                # ambiguity instead of guessing which was meant.
                raise ValidationError(f"schedule {field} step needs * or a range: {part!r}")
        if start < minimum or end > maximum:
            raise ValidationError(
                f"schedule {field} must be between {minimum} and {maximum}: {part!r}"
            )
        values.update(range(start, end + 1, step))
    if not values:
        raise ValidationError(f"schedule {field} allows no values")
    return frozenset(values)


def parse_schedule(expression: str) -> CronSchedule:
    """Parse and validate a cron-like expression."""
    cleaned = " ".join(expression.strip().lower().split())
    if not cleaned:
        raise ValidationError("schedule must not be blank")
    expanded = ALIASES.get(cleaned, cleaned)
    if expanded.startswith("@"):
        known = ", ".join(sorted(ALIASES))
        raise ValidationError(f"unknown schedule alias {cleaned!r}; known: {known}")
    parts = expanded.split(" ")
    if len(parts) != 5:
        raise ValidationError(
            "schedule needs five fields (minute hour day-of-month month"
            f" day-of-week): {expression!r}"
        )
    parsed = [
        _parse_field(text, name, minimum, maximum, names)
        for text, (name, minimum, maximum, names) in zip(parts, _FIELDS, strict=True)
    ]
    # Day-of-week 7 is Sunday in every crontab; normalise to 0.
    weekdays = frozenset(0 if day == 7 else day for day in parsed[4])
    return CronSchedule(
        expression=expanded,
        minutes=parsed[0],
        hours=parsed[1],
        days_of_month=parsed[2],
        months=parsed[3],
        days_of_week=weekdays,
        dom_restricted=parts[2] != "*",
        dow_restricted=parts[4] != "*",
    )


def next_occurrence(schedule: CronSchedule, after: datetime) -> datetime:
    """The first occurrence strictly after ``after`` (UTC, naive).

    Day-at-a-time search: a yearly schedule resolves in at most
    ~366 day checks instead of half a million minute checks, and
    the four-year bound covers 29 February schedules. A schedule
    that can never fire (31 February) is refused here, at
    definition time, not discovered by its absence.
    """
    start = after.replace(second=0, microsecond=0)
    times = sorted((hour, minute) for hour in schedule.hours for minute in schedule.minutes)
    day = start.date()
    for _ in range(366 * 4 + 2):
        candidate_day = datetime(day.year, day.month, day.day)
        if candidate_day.month in schedule.months and schedule._day_matches(candidate_day):
            for hour, minute in times:
                candidate = candidate_day.replace(hour=hour, minute=minute)
                if candidate > after:
                    return candidate
        day += timedelta(days=1)
    raise ValidationError(f"schedule {schedule.expression!r} never fires within four years")


def occurrences_between(
    schedule: CronSchedule, start: datetime, end: datetime, limit: int = 100
) -> list[datetime]:
    """Occurrences in ``(start, end]``, bounded by ``limit``."""
    if end < start:
        raise ValidationError("occurrence window end must not be before start")
    if not 1 <= limit <= MAX_OCCURRENCES:
        raise ValidationError(f"occurrence limit must be 1 to {MAX_OCCURRENCES}")
    found: list[datetime] = []
    cursor = start
    while len(found) < limit:
        upcoming = next_occurrence(schedule, cursor)
        if upcoming > end:
            break
        found.append(upcoming)
        cursor = upcoming
    return found


def describe_schedule(expression: str) -> dict[str, object]:
    """The parsed schedule as data, for CLI preview and validation."""
    schedule = parse_schedule(expression)
    return {
        "expression": schedule.expression,
        "minutes": sorted(schedule.minutes),
        "hours": sorted(schedule.hours),
        "days_of_month": sorted(schedule.days_of_month),
        "months": sorted(schedule.months),
        "days_of_week": sorted(schedule.days_of_week),
    }
