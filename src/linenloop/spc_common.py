"""Shared plumbing for the SPC round (quality II).

Measurements are integer milli-units, money integer USD cents,
ratios basis points and capability indices milli-index units;
floats and bools are refused at the boundary, exactly as
elsewhere. The statistics are exact: means and variances are
:class:`~fractions.Fraction` values, and every square root that
reaches storage (a sigma, a capability index, a gauge R&R
percentage) is rounded once by integer comparison of squares --
:func:`round_scaled_sqrt` -- never through a float, so the same
readings always produce the same stored result on any machine.
Process, supplier and operator references are coded strings
validated here; these tables are deliberately self-contained.
Segregation of duties is one helper: whoever froze, studied or
requested a thing is never who approves or closes it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from math import isqrt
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
    stamp,
)
from linenloop.tenders_common import allocate_exact
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "allocate_exact",
    "audit",
    "create_row",
    "fetch_coded",
    "floor_scaled_sqrt",
    "grade_for_bps",
    "insert_child_row",
    "list_rows",
    "mean_frac",
    "parse_readings",
    "pooled_var_frac",
    "process_code",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_milli",
    "require_second_person",
    "round_div",
    "round_fraction",
    "round_scaled_sqrt",
    "sample_var_frac",
    "stamp",
    "supplier_code",
]

CHILD_TABLES = frozenset(
    {
        "spc_subgroups",
        "spc_subgroup_readings",
        "spc_signals",
        "spc_capability_readings",
        "spc_msa_readings",
        "spc_bias_readings",
        "spc_audit_sections",
    }
)
MAX_CENTS = 10**12
# A milli-unit reading may be negative (a deviation from nominal),
# so its checker is signed; magnitudes stay well inside int64
# even after the squaring the variance arithmetic performs.
MAX_MILLI = 10**9

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def require_milli(value: int, field: str, minimum: int = -MAX_MILLI) -> int:
    """A strict integer milli-unit measurement, signed by default."""
    return v.require_strict_int(value, field, minimum, MAX_MILLI, noun="milli-unit integer")


def process_code(value: str) -> str:
    """A process reference as a coded string, validated in domain."""
    return v.require_code(value, "process code")


def supplier_code(value: str) -> str:
    """A supplier reference as a coded string, validated in domain."""
    return v.require_code(value, "supplier code")


def require_second_person(actor: str, other: str, what: str) -> None:
    """Segregation of duties: the approver is never the originator."""
    if actor.strip().lower() == other.strip().lower():
        raise ConflictError(f"{what} needs a second person; {actor} originated it")


def parse_readings(text: str, field: str = "readings") -> list[int]:
    """Comma-separated milli-unit readings from the command line."""
    readings: list[int] = []
    for part in text.split(","):
        token = part.strip()
        if not token:
            raise ValidationError(f"{field} must be comma-separated milli-unit integers")
        try:
            value = int(token)
        except ValueError:
            raise ValidationError(
                f"{field} must be comma-separated milli-unit integers: {token!r}"
            ) from None
        readings.append(require_milli(value, field))
    if not readings:
        raise ValidationError(f"{field} must name at least one reading")
    return readings


def mean_frac(values: Sequence[int]) -> Fraction:
    """Exact mean of integer readings."""
    return Fraction(sum(values), len(values))


def sample_var_frac(values: Sequence[int]) -> Fraction:
    """Exact sample variance (n-1 denominator) of integer readings."""
    n = len(values)
    if n < 2:
        raise ValidationError("a variance needs at least two readings")
    total = sum(values)
    squares = sum(value * value for value in values)
    return Fraction(n * squares - total * total, n * (n - 1))


def pooled_var_frac(groups: Sequence[Sequence[int]]) -> Fraction:
    """Exact pooled within-group variance across subgroups."""
    if not any(len(group) >= 2 for group in groups):
        raise ValidationError("pooled variance needs a subgroup of at least two readings")
    # Each group's SS is (n*squares - total^2)/n with n-1 degrees
    # of freedom; pooling sums the SS and the degrees separately.
    ss = sum(
        (
            Fraction(
                len(group) * sum(value * value for value in group) - sum(group) ** 2,
                len(group),
            )
            for group in groups
            if len(group) >= 2
        ),
        Fraction(0),
    )
    return ss / sum(len(group) - 1 for group in groups if len(group) >= 2)


def _sqrt_ratio_parts(scale: Fraction, radicand: Fraction) -> tuple[int, int, int]:
    """``scale * sqrt(radicand)`` as ``num * sqrt(rad) / den``."""
    if radicand < 0:
        raise ValidationError("square root of a negative variance")
    num = abs(scale.numerator)
    den = scale.denominator * radicand.denominator
    rad = radicand.numerator * radicand.denominator
    # num*sqrt(rad)/den == |scale|*sqrt(radicand): the denominator
    # of the radicand is folded into both sides so every term is
    # an integer and comparisons of squares stay exact.
    return num, den, rad


def round_scaled_sqrt(scale: Fraction, radicand: Fraction) -> int:
    """``scale * sqrt(radicand)`` rounded half away from zero, exactly.

    Sigmas, capability indices and R&R percentages are all of
    this shape. The candidate integer is found with ``isqrt``
    and then corrected by comparing squares, so the rounding is
    provably the nearest integer -- no float ever participates.
    """
    if scale == 0 or radicand == 0:
        return 0
    num, den, rad = _sqrt_ratio_parts(scale, radicand)
    target = 4 * num * num * rad
    candidate = isqrt(num * num * rad) // den
    while (2 * candidate + 1) ** 2 * den * den <= target:
        candidate += 1
    while candidate > 0 and (2 * candidate - 1) ** 2 * den * den > target:
        candidate -= 1
    return candidate if scale > 0 else -candidate


def floor_scaled_sqrt(scale: Fraction, radicand: Fraction) -> int:
    """``floor(scale * sqrt(radicand))`` for non-negative inputs, exactly."""
    if scale < 0:
        raise ValidationError("floor_scaled_sqrt needs a non-negative scale")
    if scale == 0 or radicand == 0:
        return 0
    num, den, rad = _sqrt_ratio_parts(scale, radicand)
    candidate = isqrt(num * num * rad) // den
    while (candidate + 1) ** 2 * den * den <= num * num * rad:
        candidate += 1
    while candidate > 0 and candidate**2 * den * den > num * num * rad:
        candidate -= 1
    return candidate


def grade_for_bps(score_bps: int) -> str:
    """Supplier grade bands shared by audits and scorecards."""
    if score_bps >= 9000:
        return "A"
    if score_bps >= 8000:
        return "B"
    if score_bps >= 7000:
        return "C"
    return "D"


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
    return create_coded(db, actor, table, entity, label, values, detail)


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
