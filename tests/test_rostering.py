"""Rostering rules: each cap, rest, overlap, and seeded properties."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest

from linenloop.errors import ValidationError
from linenloop.rostering import (
    RosterRules,
    ShiftInterval,
    check_candidate,
    overtime_minutes,
    paid_minutes_between,
)

RULES = RosterRules()


def shift(code: str, start: str, hours: float, break_minutes: int = 30) -> ShiftInterval:
    begins = datetime.fromisoformat(start)
    return ShiftInterval(code, begins, begins + timedelta(hours=hours), break_minutes)


def rules_of(violations: list) -> list[str]:  # type: ignore[type-arg]
    return [v.rule for v in violations]


def test_clean_shift_has_no_violations() -> None:
    existing = [shift("A", "2027-01-04T06:00", 8)]
    assert check_candidate(existing, shift("B", "2027-01-05T06:00", 8), RULES) == []


def test_overlap_and_rest() -> None:
    existing = [shift("A", "2027-01-04T06:00", 8)]
    assert "overlap" in rules_of(
        check_candidate(existing, shift("B", "2027-01-04T12:00", 8), RULES)
    )
    # Finishing 14:00 and starting 22:00 leaves 8h rest, under the 11h rule.
    late = check_candidate(existing, shift("B", "2027-01-04T22:00", 4, 0), RULES)
    assert "rest" in rules_of(late)


def test_break_daily_and_weekly_caps() -> None:
    long_day = shift("A", "2027-01-04T06:00", 13, 30)
    assert "daily_hours" in rules_of(check_candidate([], long_day, RULES))
    no_break = shift("A", "2027-01-04T06:00", 8, 0)
    assert "break" in rules_of(check_candidate([], no_break, RULES))
    week = [shift(f"D{i}", f"2027-01-0{4 + i}T06:00", 10) for i in range(5)]
    sixth = shift("D5", "2027-01-09T06:00", 10)
    assert "weekly_hours" in rules_of(check_candidate(week, sixth, RULES))


def test_consecutive_days_cap() -> None:
    days = [shift(f"D{i}", f"2027-01-{4 + i:02d}T06:00", 6) for i in range(6)]
    seventh = shift("D6", "2027-01-10T06:00", 6)
    assert "consecutive_days" in rules_of(check_candidate(days, seventh, RULES))
    # A rest day resets the run.
    after_gap = shift("D7", "2027-01-12T06:00", 6)
    assert "consecutive_days" not in rules_of(check_candidate(days, after_gap, RULES))


def test_invalid_intervals_and_rules_refused() -> None:
    with pytest.raises(ValidationError, match="end after"):
        check_candidate([], shift("A", "2027-01-04T06:00", 0), RULES)
    with pytest.raises(ValidationError, match="positive"):
        RosterRules(max_daily_minutes=0)
    with pytest.raises(ValidationError, match="cover a full day"):
        RosterRules(max_daily_minutes=1000, max_weekly_minutes=900)
    assert overtime_minutes(2600, 2400) == 200
    assert overtime_minutes(2000, 2400) == 0


def test_night_detection_and_paid_window() -> None:
    night = shift("N", "2027-01-04T22:00", 8)
    assert night.is_night
    assert not shift("D", "2027-01-04T06:00", 8).is_night
    shifts = [night, shift("D", "2027-01-06T06:00", 8)]
    total = paid_minutes_between(shifts, datetime(2027, 1, 4), datetime(2027, 1, 6))
    assert total == night.paid_minutes


def test_seeded_random_rosters_never_crash_and_respect_overlap() -> None:
    rng = random.Random(20261224)
    base = datetime(2027, 1, 4, 6, 0)
    for trial in range(200):
        existing = []
        for index in range(rng.randrange(0, 8)):
            start = base + timedelta(days=rng.randrange(0, 14), hours=rng.choice((0, 6, 12)))
            existing.append(
                ShiftInterval(
                    f"S{trial}-{index}", start, start + timedelta(hours=rng.choice((4, 8, 12))), 30
                )
            )
        start = base + timedelta(days=rng.randrange(0, 14))
        candidate = ShiftInterval("C", start, start + timedelta(hours=8), 30)
        violations = check_candidate(existing, candidate, RULES)
        overlaps = [
            s
            for s in existing
            if candidate.starts_at < s.ends_at and s.starts_at < candidate.ends_at
        ]
        if overlaps:
            assert "overlap" in rules_of(violations)
