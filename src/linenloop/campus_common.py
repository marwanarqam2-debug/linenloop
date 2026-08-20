"""Shared vocabulary for the campus round (education II).

Care-education already looks after personal garments in care homes
and schools; this round is the institution itself -- a university,
boarding school, day school or sports academy running halls of
residence, term calendars, bed-linen programmes, changeover waves,
sports kits, fitting sessions, student laundry credit, lost
property and charge runs apportioned across halls and teams. The
shapes that repeat are exact ones: par levels derived from
occupancy with a spare ratio in basis points, crew load spread over
the days of a wave, kit loss priced in integer cents, and a charge
total split by largest remainder so the lines reconcile to the cent
they were split from. Money is integer USD cents, ratios are basis
points, and every date a decision depends on is explicit; nothing
here reads the clock or wraps the shared record plumbing, which the
entity modules import directly from :mod:`linenloop.records`.
"""

from __future__ import annotations

from datetime import date, timedelta
from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ceil_div, ratio_bps, round_div
from linenloop.errors import ValidationError
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CHILD_TABLES",
    "INSTITUTION_KINDS",
    "LOST_KINDS",
    "SPORTS",
    "WAVE_KINDS",
    "apportion",
    "claim_deadline",
    "daily_load",
    "kit_charge_cents",
    "occupancy_bps",
    "par_sets",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_order",
    "require_within",
]

CHILD_TABLES = frozenset({"campus_credit_entries", "campus_charge_lines"})
MAX_CENTS = 10**12
INSTITUTION_KINDS = ("university", "boarding", "day", "sports_academy")
WAVE_KINDS = ("arrival", "departure", "midterm")
SPORTS = (
    "rugby",
    "football",
    "hockey",
    "netball",
    "cricket",
    "rowing",
    "athletics",
    "basketball",
    "other",
)
LOST_KINDS = (
    "kit",
    "uniform",
    "bedding",
    "towel",
    "bag",
    "electronics",
    "documents",
    "other",
)
# A term window longer than a year is a data-entry error, not a term;
# bounding it keeps peak-plan day iteration honest and finite.
MAX_TERM_DAYS = 400
MAX_PEAK_DAYS = 92

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def party_code(value: str, field: str) -> str:
    """A student, claimant, cohort or opponent reference as a code."""
    return v.require_code(value, field)


def par_sets(occupied_beds: int, spare_bps: int) -> int:
    """Bed-linen sets to hold for a hall: occupancy plus spare, up.

    The spare ratio covers sets in the wash, in transit and held for
    damage, so par is the occupied beds scaled by
    ``(10000 + spare_bps) / 10000`` rounded up -- a fraction of a set
    is a bed without linen, so the rounding is always in the hall's
    favour and never a silent clamp of the operator's ratio.
    """
    require_count(occupied_beds, "occupied beds")
    require_bps(spare_bps, "spare basis points")
    return ceil_div(occupied_beds * (BPS_WHOLE + spare_bps), BPS_WHOLE)


def occupancy_bps(occupied_beds: int, bed_capacity: int) -> int:
    """Occupancy as basis points of capacity; an empty hall is zero."""
    require_count(occupied_beds, "occupied beds")
    require_count(bed_capacity, "bed capacity", 1)
    return ratio_bps(occupied_beds, bed_capacity)


def daily_load(beds: int, starts_on: date, ends_on: date) -> int:
    """Beds a changeover crew must turn each day of a wave, up.

    The wave's beds are spread over its inclusive days; the ceiling
    is the crew commitment, because a part-day of beds still needs
    the crew that day. Crew capacity is checked against this figure,
    never against the wave total, which would hide a short wave.
    """
    require_count(beds, "wave beds", 1)
    require_date_order(starts_on, ends_on, "wave start date", "wave end date")
    days = (ends_on - starts_on).days + 1
    return ceil_div(beds, days)


def kit_charge_cents(lost: int, damaged: int, unit_cost_cents: int, damage_bps: int) -> int:
    """What a fixture owes for kit not returned whole, in cents.

    A lost set costs its full replacement unit cost; a damaged set
    costs the damage ratio of that cost, rounded half-up once on the
    damaged total rather than per set, so the charge does not drift
    with how the damage was counted. Returned sets cost nothing here:
    washing them is the programme, not a charge.
    """
    require_count(lost, "lost kit sets")
    require_count(damaged, "damaged kit sets")
    require_cents(unit_cost_cents, "kit unit cost cents", 1)
    require_bps(damage_bps, "damage basis points")
    damage = round_div(damaged * unit_cost_cents * damage_bps, BPS_WHOLE)
    return lost * unit_cost_cents + damage


def claim_deadline(found_on: date, window_days: int) -> date:
    """The last day lost property may be claimed, inclusive.

    The window is counted from the day after finding, so a thirty-day
    window on an item found on the fifteenth closes on the fifteenth
    of the next month; disposal is lawful only the day after.
    """
    require_count(window_days, "claim window days", 1, 365)
    return found_on + timedelta(days=window_days)


def apportion(total_cents: int, weights: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Split cents across weighted targets by largest remainder.

    Each target's exact share is a Fraction of the total; floors are
    taken first and the leftover cents go one each to the largest
    fractional remainders, ties broken by the order targets were
    given (callers pass code order, so the split is deterministic and
    reproducible from the stored weights). The lines therefore sum
    to the total exactly -- a charge run that does not reconcile to
    its own total is not a rounding choice, it is an error. A zero
    weight earns exactly zero and never a remainder cent.
    """
    require_cents(total_cents, "charge total cents", 1)
    if not weights:
        raise ValidationError("apportionment needs at least one target")
    seen: set[str] = set()
    for key, weight in weights:
        require_count(weight, f"weight for {key}")
        if key in seen:
            raise ValidationError(f"apportionment names target {key} twice")
        seen.add(key)
    total_weight = sum(weight for _, weight in weights)
    if total_weight <= 0:
        raise ValidationError("apportionment weights must sum to more than zero")
    shares: list[tuple[str, int, Fraction]] = []
    for key, weight in weights:
        exact = Fraction(total_cents * weight, total_weight)
        floor = exact.numerator // exact.denominator
        shares.append((key, floor, exact - floor))
    leftover = total_cents - sum(floor for _, floor, _ in shares)
    ranked = sorted(range(len(shares)), key=lambda index: (-shares[index][2], index))
    amounts = [floor for _, floor, _ in shares]
    for index in ranked[:leftover]:
        amounts[index] += 1
    return [(key, amounts[position]) for position, (key, _, _) in enumerate(shares)]


def require_date_order(earlier: date, later: date, earlier_field: str, later_field: str) -> None:
    """Refuse a reversed date pair, naming both fields."""
    if later < earlier:
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def require_within(day: date, starts_on: date, ends_on: date, field: str, window: str) -> None:
    """Refuse a date outside an inclusive window, naming the window."""
    if day < starts_on or day > ends_on:
        raise ValidationError(
            f"{field} {day.isoformat()} is outside {window} "
            f"({starts_on.isoformat()} to {ends_on.isoformat()})"
        )
