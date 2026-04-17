"""Shared plumbing for the stay round (hospitality II).

Serviced apartments, holiday parks and student halls share one
shape: a property of units, linen packs priced per set, bookings
or term contracts occupying units, and changeovers that swap the
linen between occupants. The rules that must not drift between
those modules live here once: which unit kinds a property kind
may hold, exact par and peak-uplift arithmetic, date-overlap
tests, and largest-remainder apportionment of a shared cost pool
so apportioned cents always sum to the pool they split. Money is
integer USD cents, ratios are basis points, and nothing here
clamps, defaults or rounds silently -- every division states its
rounding rule and invalid input fails loudly.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ceil_div, ratio_bps, round_div
from linenloop.db import Database, Row
from linenloop.errors import ConflictError, ValidationError
from linenloop.records import child_inserter
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "PROPERTY_KINDS",
    "UNIT_KINDS",
    "UNIT_KINDS_BY_PROPERTY",
    "apportion_cents",
    "ceil_div",
    "count_rows",
    "overlaps",
    "peak_charge_cents",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_range",
    "require_no_overlap",
    "round_div",
]

CHILD_TABLES = frozenset({"stay_pack_lines", "stay_charge_lines"})
MAX_CENTS = 10**12
PROPERTY_KINDS = ("serviced_apartments", "holiday_park", "student_hall")
UNIT_KINDS = ("apartment", "studio", "lodge", "pitch", "ensuite_room", "shared_room")
# A pitch belongs on a park and an ensuite room in a hall; letting
# either into the wrong property would make every later rule
# (seasons, term contracts, bookings) ambiguous, so the pairing
# is refused at unit creation rather than patched downstream.
UNIT_KINDS_BY_PROPERTY: dict[str, tuple[str, ...]] = {
    "serviced_apartments": ("apartment", "studio"),
    "holiday_park": ("lodge", "pitch", "apartment"),
    "student_hall": ("ensuite_room", "shared_room", "studio"),
}

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)
insert_child_row = child_inserter(CHILD_TABLES)


def count_rows(db: Database, sql: str, params: tuple[object, ...] = ()) -> int:
    """One ``COUNT(*) AS n`` aggregate; absence reads as zero."""
    row = db.query_one(sql, params)
    return int(row["n"]) if row else 0


def require_date_range(
    starts_on: str, ends_on: str, start_field: str, end_field: str
) -> tuple[date, date]:
    """An inclusive date range; reversed ranges fail loudly."""
    start = v.parse_date(starts_on, start_field)
    end = v.parse_date(ends_on, end_field)
    if end < start:
        raise ValidationError(f"{end_field} must not be before {start_field}")
    return start, end


def overlaps(a_start: date, a_end: date, b_start: str, b_end: str) -> bool:
    """Inclusive date-range overlap against stored ISO text."""
    return a_start.isoformat() <= b_end and b_start <= a_end.isoformat()


def require_no_overlap(
    db: Database,
    sql: str,
    params: tuple[object, ...],
    message: str,
) -> None:
    """Refuse when ``sql`` (a clash probe) finds any row.

    The probe is a code literal from the owning module with every
    value bound, exactly like the fetch shapes in ``records``; the
    refusal wording stays with the caller, who knows what clashed.
    """
    clash = db.query_one(sql, params)
    if clash is not None:
        raise ConflictError(f"{message}: {clash['code']}")


def peak_charge_cents(base_cents: int, peak_bps: int) -> int:
    """A charge moved by a seasonal peak uplift, rounded once.

    ``peak_bps`` is an uplift over the base (2500 means +25%), so
    the multiplier is ``(10000 + peak_bps) / 10000`` applied with
    half-away-from-zero rounding at the single final division.
    """
    require_bps(peak_bps, "peak basis points")
    return round_div(base_cents * (BPS_WHOLE + peak_bps), BPS_WHOLE)


def apportion_cents(total_cents: int, weights: list[int]) -> list[int]:
    """Split ``total_cents`` by weight, largest remainder first.

    Each share starts at the exact fraction's floor; the leftover
    cents go one each to the largest fractional remainders, ties
    broken by position so the split is deterministic. The shares
    therefore always sum to the total -- a shared laundry pool
    apportioned over units neither gains nor loses a cent.
    """
    if total_cents < 0:
        raise ValidationError(f"apportioned total must not be negative: {total_cents}")
    if not weights or any(weight <= 0 for weight in weights):
        raise ValidationError("apportionment weights must all be positive")
    whole = sum(weights)
    exact = [Fraction(total_cents * weight, whole) for weight in weights]
    shares = [share.numerator // share.denominator for share in exact]
    leftover = total_cents - sum(shares)
    order = sorted(range(len(weights)), key=lambda i: (-(exact[i] - shares[i]), i))
    for index in order[:leftover]:
        shares[index] += 1
    return shares


def unit_row(db: Database, unit_id: int) -> Row:
    """A unit by id; absence is a broken invariant, not input."""
    row = db.query_one(
        "SELECT u.*, p.code AS property_code, p.kind AS property_kind,"
        " p.status AS property_status FROM stay_units u"
        " JOIN stay_properties p ON p.id = u.property_id WHERE u.id = ?",
        (unit_id,),
    )
    if row is None:
        raise ConflictError(f"stay unit {unit_id} vanished")
    return row
