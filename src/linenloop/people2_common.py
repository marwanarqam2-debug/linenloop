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
round's process and supplier codes do. Segregation of duties is
one helper: whoever created or assessed a thing is never who
adopts, closes or voids it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from typing import Any

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_div, round_fraction
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import (
    audit_row,
    child_inserter,
    create_coded,
    fetch_coded_row,
    list_select,
    move_status,
    require_active_row,
    row_by_id,
    stamp,
)
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "audit",
    "create_row",
    "fetch_coded",
    "grade_for_bps",
    "insert_child_row",
    "list_rows",
    "move_row_status",
    "parse_int_list",
    "ratio_bps",
    "require_active_row",
    "require_bps",
    "require_cents",
    "require_count",
    "require_second_person",
    "round_div",
    "round_fraction",
    "row_by_id",
    "stamp",
    "variance_milli",
    "worker_code",
]

CODED_TABLES = frozenset(
    {
        "people2_programmes",
        "people2_milestones",
        "people2_cohorts",
        "people2_mentors",
        "people2_apprentices",
        "people2_assessments",
        "people2_wellbeing_programmes",
        "people2_initiatives",
        "people2_surveys",
        "people2_absence_snapshots",
        "people2_shift_patterns",
        "people2_optimisation_runs",
        "people2_overtime_rounds",
    }
)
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


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the decider is never the originator."""
    if actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} originated it")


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


def fetch_coded(db: Database, select: str, code: str, label: str) -> Row:
    return fetch_coded_row(db, select, code, label)


def create_row(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    values: dict[str, object],
    detail: dict[str, object] | None = None,
) -> int:
    return create_coded(db, actor, table, entity, label, values, detail, allowed=CODED_TABLES)


def move_row_status(
    db: Database,
    actor: str,
    table: str,
    entity: str,
    label: str,
    row: Row,
    status: str,
    transitions: dict[str, tuple[str, ...]],
    extra: Mapping[str, object] | None = None,
) -> None:
    move_status(
        db,
        actor,
        table,
        entity,
        label,
        row,
        status,
        transitions,
        extra=extra,
        allowed=CODED_TABLES,
    )


def list_rows(
    db: Database, select: str, order_by: str, limit: int, *filters: tuple[str, object]
) -> list[Row]:
    return list_select(db, select, order_by, limit, *filters)


insert_child_row = child_inserter(CHILD_TABLES)


def audit(
    db: Database,
    actor: str,
    action: str,
    entity: str,
    row_id: int | None,
    detail: Mapping[str, Any],
) -> None:
    audit_row(db, actor, action, entity, row_id, detail)
