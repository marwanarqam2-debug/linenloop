"""Shared plumbing for the people II round.

People I registered staff, courses and roster shifts; the workforce
round assessed skills and priced overtime cover. This round is the
development layer above them: apprenticeship programmes with
mentors, milestones and graded assessments, wellbeing programmes
with participation and exactly scored surveys, shift-pattern
templates judged by fatigue and rest rules and optimised for
coverage and fairness, and overtime allocated to equalise totals
rather than to minimise cost.

Money is integer USD cents, ratios basis points, durations whole
minutes; floats and bools are refused at the boundary. Worker
references are coded strings (the staff code, where one exists)
validated here, not foreign keys, so a survey response or an
absence snapshot stands as its own record exactly as the SPC
round's process and supplier codes do. Coded-entity writes,
status moves, listings and audit go through the shared records
shapes directly; segregation of duties is
:func:`linenloop.records.require_second_person`.
"""

from __future__ import annotations

from collections.abc import Sequence
from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div, round_fraction
from linenloop.errors import ValidationError
from linenloop.records import (
    child_inserter,
    require_active_row,
    require_second_person,
    stamp,
)
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "grade_for_bps",
    "insert_child_row",
    "parse_int_list",
    "ratio_bps",
    "require_active_row",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "round_fraction",
    "stamp",
    "variance_milli",
    "worker_code",
]

CHILD_TABLES = frozenset(
    {
        "people2_participation",
        "people2_survey_questions",
        "people2_survey_responses",
        "people2_survey_answers",
        "people2_survey_dimensions",
        "people2_pattern_slots",
        "people2_optimisation_candidates",
        "people2_overtime_entries",
    }
)
MAX_CENTS = 10**12

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def worker_code(value: str) -> str:
    """A worker reference as a coded string, validated in domain."""
    return v.require_code(value, "worker code")


def grade_for_bps(score_bps: int) -> str:
    """Apprenticeship grade bands shared by progress and completion."""
    if score_bps >= 9000:
        return "distinction"
    if score_bps >= 7500:
        return "merit"
    if score_bps >= 5000:
        return "pass"
    return "fail"


def variance_milli(values: Sequence[int]) -> int:
    """Population variance of integers, scaled by 1000, exact.

    Fairness is a variance (nights per worker, overtime totals);
    storing it in milli-units keeps the exact fraction's rounding
    to one presentation step, never a float.
    """
    if not values:
        return 0
    n = len(values)
    total = sum(values)
    squares = sum(value * value for value in values)
    return round_fraction(Fraction(1000 * (n * squares - total * total), n * n))


def parse_int_list(text: str, field: str) -> list[int]:
    """Comma-separated integers from the command line."""
    values: list[int] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValidationError(f"{field} must be comma-separated integers")
        try:
            values.append(int(token))
        except ValueError:
            raise ValidationError(f"{field} must be comma-separated integers: {token!r}") from None
    if not values:
        raise ValidationError(f"{field} must name at least one value")
    return values


insert_child_row = child_inserter(CHILD_TABLES)
