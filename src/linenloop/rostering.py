"""Rostering rules: pure working-time checks over a person's shifts.

The rules are the ones a laundry roster actually breaks: overlapping
shifts, too little rest between shifts, daily and weekly hour caps,
too many consecutive working days, and night work following an early
start. They are pure functions over shift intervals so they can be
property-tested and reused by both the assignment gate (refuse) and the
roster audit (report), which must never disagree.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from linenloop.errors import ValidationError


@dataclass(frozen=True)
class ShiftInterval:
    code: str
    starts_at: datetime
    ends_at: datetime
    break_minutes: int = 0

    @property
    def paid_minutes(self) -> int:
        span = int((self.ends_at - self.starts_at).total_seconds() // 60)
        return span - self.break_minutes

    @property
    def is_night(self) -> bool:
        """Touches 23:00-05:00, the hours rest rules care about."""
        cursor = self.starts_at
        while cursor < self.ends_at:
            if cursor.hour >= 23 or cursor.hour < 5:
                return True
            cursor += timedelta(hours=1)
        return False


@dataclass(frozen=True)
class RosterRules:
    max_daily_minutes: int = 12 * 60
    max_weekly_minutes: int = 48 * 60
    min_rest_minutes: int = 11 * 60
    max_consecutive_days: int = 6
    min_break_after_minutes: int = 6 * 60
    min_break_minutes: int = 30

    def __post_init__(self) -> None:
        for name in (
            "max_daily_minutes",
            "max_weekly_minutes",
            "min_rest_minutes",
            "max_consecutive_days",
            "min_break_after_minutes",
            "min_break_minutes",
        ):
            if getattr(self, name) <= 0:
                raise ValidationError(f"roster rule {name} must be positive")
        if self.max_daily_minutes > 24 * 60:
            raise ValidationError("max daily minutes cannot exceed a day")
        if self.max_weekly_minutes < self.max_daily_minutes:
            raise ValidationError("max weekly minutes must cover a full day")


@dataclass(frozen=True)
class Violation:
    rule: str
    detail: str
    shift_codes: tuple[str, ...]


def validate_interval(shift: ShiftInterval) -> None:
    if shift.ends_at <= shift.starts_at:
        raise ValidationError(f"shift {shift.code} must end after it starts")
    if shift.break_minutes < 0:
        raise ValidationError(f"shift {shift.code} break must not be negative")
    if shift.paid_minutes <= 0:
        raise ValidationError(f"shift {shift.code} break consumes the whole shift")
    if shift.ends_at - shift.starts_at > timedelta(hours=24):
        raise ValidationError(f"shift {shift.code} spans more than 24 hours")


def _overlaps(a: ShiftInterval, b: ShiftInterval) -> bool:
    return a.starts_at < b.ends_at and b.starts_at < a.ends_at


def check_candidate(
    existing: list[ShiftInterval], candidate: ShiftInterval, rules: RosterRules
) -> list[Violation]:
    """Violations ``candidate`` would introduce against ``existing``."""
    validate_interval(candidate)
    for shift in existing:
        validate_interval(shift)
    violations: list[Violation] = []
    if (
        candidate.paid_minutes > rules.min_break_after_minutes
        and candidate.break_minutes < rules.min_break_minutes
    ):
        violations.append(
            Violation(
                "break",
                f"shift {candidate.code} runs {candidate.paid_minutes} paid minutes"
                f" with only a {candidate.break_minutes} minute break",
                (candidate.code,),
            )
        )
    for other in existing:
        if _overlaps(candidate, other):
            violations.append(
                Violation(
                    "overlap",
                    f"shift {candidate.code} overlaps {other.code}",
                    (candidate.code, other.code),
                )
            )
            continue
        gap = (
            candidate.starts_at - other.ends_at
            if candidate.starts_at >= other.ends_at
            else other.starts_at - candidate.ends_at
        )
        gap_minutes = int(gap.total_seconds() // 60)
        if gap_minutes < rules.min_rest_minutes:
            violations.append(
                Violation(
                    "rest",
                    f"only {gap_minutes} minutes rest between {other.code}"
                    f" and {candidate.code}; {rules.min_rest_minutes} required",
                    (candidate.code, other.code),
                )
            )
    combined = sorted([*existing, candidate], key=lambda s: s.starts_at)
    violations.extend(_daily_violations(combined, rules, candidate))
    violations.extend(_weekly_violations(combined, rules, candidate))
    violations.extend(_consecutive_violations(combined, rules, candidate))
    return violations


def _daily_violations(
    shifts: list[ShiftInterval], rules: RosterRules, focus: ShiftInterval
) -> list[Violation]:
    # Paid minutes are attributed to the calendar day the shift starts;
    # a night shift crossing midnight still belongs to its start day,
    # which is how rosters are published and paid.
    by_day: dict[object, list[ShiftInterval]] = {}
    for shift in shifts:
        by_day.setdefault(shift.starts_at.date(), []).append(shift)
    result: list[Violation] = []
    for day, day_shifts in sorted(by_day.items(), key=lambda item: str(item[0])):
        total = sum(s.paid_minutes for s in day_shifts)
        if total > rules.max_daily_minutes and focus in day_shifts:
            result.append(
                Violation(
                    "daily_hours",
                    f"{total} paid minutes on {day} exceeds the"
                    f" {rules.max_daily_minutes} minute daily cap",
                    tuple(s.code for s in day_shifts),
                )
            )
    return result


def _weekly_violations(
    shifts: list[ShiftInterval], rules: RosterRules, focus: ShiftInterval
) -> list[Violation]:
    # Rolling seven days ending on the candidate's start, not calendar
    # weeks: a Mon-Sun cap can be gamed by stacking both sides of Sunday.
    window_start = focus.starts_at - timedelta(days=7)
    window = [s for s in shifts if window_start < s.starts_at <= focus.starts_at]
    total = sum(s.paid_minutes for s in window)
    if total > rules.max_weekly_minutes:
        return [
            Violation(
                "weekly_hours",
                f"{total} paid minutes in the seven days to {focus.starts_at.date()}"
                f" exceeds the {rules.max_weekly_minutes} minute cap",
                tuple(s.code for s in window),
            )
        ]
    return []


def _consecutive_violations(
    shifts: list[ShiftInterval], rules: RosterRules, focus: ShiftInterval
) -> list[Violation]:
    days = sorted({s.starts_at.date() for s in shifts})
    focus_day = focus.starts_at.date()
    run = 1
    cursor = focus_day
    day_set = set(days)
    while cursor - timedelta(days=1) in day_set:
        cursor -= timedelta(days=1)
        run += 1
    cursor = focus_day
    while cursor + timedelta(days=1) in day_set:
        cursor += timedelta(days=1)
        run += 1
    if run > rules.max_consecutive_days:
        return [
            Violation(
                "consecutive_days",
                f"{run} consecutive working days around {focus_day} exceeds"
                f" the {rules.max_consecutive_days} day cap",
                (focus.code,),
            )
        ]
    return []


def paid_minutes_between(shifts: list[ShiftInterval], start: datetime, end: datetime) -> int:
    """Paid minutes of shifts starting in ``[start, end)``."""
    return sum(s.paid_minutes for s in shifts if start <= s.starts_at < end)


def overtime_minutes(paid: int, contract_minutes: int) -> int:
    if paid < 0 or contract_minutes < 0:
        raise ValidationError("minutes must not be negative")
    return max(0, paid - contract_minutes)
