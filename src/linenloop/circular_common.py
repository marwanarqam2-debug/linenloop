"""Shared plumbing for the circular round (sustainability II).

ESG already states carbon and the textile round already balances
end-of-life mass in aggregate; this round follows the physical
textile itself. End-of-life lots carry a fibre composition in
basis points summing to exactly 10000, sorting runs split a lot
into reuse, recycle, downcycle and landfill streams reconciling
to the gram, and shipments move one stream to a recycling partner
whose accepted fibres, share caps, process kind, certification
and period capacity all have to fit before a gram is committed.
Chain-of-custody handovers prove who held the load, fibre-to-
fibre output batches measure recycled yield net of contamination,
and recycled-content claims may never exceed verified output.
Extended producer responsibility sits beside the physical flow:
obligations per market and category accrue an exact fee from
placed-on-market grams at a per-kilogram rate, eco-modulated by
recycled share, rounded once, and settled to the cent by a second
person. Mass is integer grams, money integer USD cents, ratios
basis points; no REAL column and no float touches the domain.
"""

from __future__ import annotations

from datetime import date
from fractions import Fraction

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, ratio_bps, round_fraction
from linenloop.errors import ValidationError
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CATEGORIES",
    "CHILD_TABLES",
    "CLAIM_KINDS",
    "DISCOUNT_TIERS",
    "FIBRES",
    "MAX_GRAMS",
    "OUTCOMES",
    "PROCESSES",
    "PROCESS_STREAMS",
    "SOURCE_KINDS",
    "STREAMS",
    "allocate_grams",
    "category",
    "discount_bps_for",
    "fee_cents_for",
    "fibre",
    "outcome",
    "party_code",
    "process",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_order",
    "require_grams",
    "require_period",
    "source_kind",
    "stream",
    "stream_fits_process",
    "weighted_score_bps",
]

# Child rows carry no code of their own; the parent mutation is
# audited. The allowlist is passed to records.insert_child directly
# because table identifiers cannot be bound parameters.
CHILD_TABLES = frozenset(
    {
        "circular_partner_fibres",
        "circular_lot_fibres",
        "circular_sorting_outcomes",
        "circular_custody",
        "circular_epr_placements",
    }
)
MAX_GRAMS = 10**12
MAX_CENTS = 10**12
FIBRES = (
    "cotton",
    "polyester",
    "linen",
    "wool",
    "viscose",
    "nylon",
    "acrylic",
    "elastane",
)
PROCESSES = (
    "reuse",
    "mechanical_recycling",
    "chemical_recycling",
    "downcycling",
    "disposal",
)
STREAMS = ("reuse", "recycle", "downcycle", "landfill")
OUTCOMES = STREAMS
# Which sorted streams each partner process may honestly take. A
# chemical recycler taking the landfill stream, or a disposal site
# taking the recycle stream, would launder the diversion figures,
# so compatibility is a write-time refusal, not a report footnote.
PROCESS_STREAMS: dict[str, tuple[str, ...]] = {
    "reuse": ("reuse",),
    "mechanical_recycling": ("recycle", "downcycle"),
    "chemical_recycling": ("recycle",),
    "downcycling": ("downcycle",),
    "disposal": ("landfill",),
}
SOURCE_KINDS = (
    "customer_return",
    "end_of_contract",
    "plant_reject",
    "damage",
    "surplus",
)
CATEGORIES = (
    "bed_linen",
    "towels",
    "table_linen",
    "workwear",
    "uniforms",
    "healthcare_textiles",
)
CLAIM_KINDS = ("recycled_content", "fibre_to_fibre", "diversion")
# Eco-modulation tiers: (minimum recycled share bps, fee discount
# bps), best first. The discount is derived from the share at
# obligation creation and stored, so a later tier change never
# rewrites an accrued fee.
DISCOUNT_TIERS: tuple[tuple[int, int], ...] = (
    (8000, 2000),
    (5000, 1000),
    (2000, 500),
    (0, 0),
)
# A received load short by more than this share needs a written
# discrepancy note; small moisture and scale differences do not.
DISCREPANCY_NOTE_BPS = 200

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_grams = count_checker(0, MAX_GRAMS)
require_bps = bps_checker(BPS_WHOLE)


def party_code(value: str, field: str) -> str:
    """An origin, operator or custodian reference as a coded string."""
    return v.require_code(value, field)


def fibre(value: str) -> str:
    """One fibre kind from the closed vocabulary."""
    return v.require_choice(value, FIBRES, "fibre kind")


def process(value: str) -> str:
    """One partner process kind from the closed vocabulary."""
    return v.require_choice(value, PROCESSES, "process kind")


def stream(value: str) -> str:
    """One sorted stream kind from the closed vocabulary."""
    return v.require_choice(value, STREAMS, "stream kind")


def outcome(value: str) -> str:
    """One sorting outcome; outcomes and streams share a vocabulary."""
    return v.require_choice(value, OUTCOMES, "outcome kind")


def source_kind(value: str) -> str:
    """Where an end-of-life lot came from."""
    return v.require_choice(value, SOURCE_KINDS, "source kind")


def category(value: str) -> str:
    """One EPR product category from the closed vocabulary."""
    return v.require_choice(value, CATEGORIES, "category")


def stream_fits_process(stream_kind: str, process_kind: str) -> bool:
    """Whether a partner process may take a sorted stream."""
    return stream_kind in PROCESS_STREAMS[process_kind]


def require_date_order(earlier: date, later: date, earlier_field: str, later_field: str) -> None:
    """Refuse a reversed date pair, naming both fields."""
    if later < earlier:
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def require_period(period_start: str, period_end: str) -> tuple[date, date]:
    """An inclusive explicit period; reversed periods fail loudly."""
    return v.parse_period(period_start, period_end)


def allocate_grams(total_grams: int, shares: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Split ``total_grams`` by basis-point shares, exactly.

    Largest-remainder allocation: every fibre gets the floor of
    its exact share, then the leftover grams go one each to the
    largest fractional remainders, ties broken by fibre name so
    the split is deterministic. The parts always sum to the
    total; a naive per-fibre rounding would invent or lose grams
    on every mixed lot.
    """
    if sum(share for _, share in shares) != BPS_WHOLE:
        raise ValidationError("fibre shares must sum to exactly 10000 bps to allocate grams")
    exact = [(name, Fraction(total_grams * share, BPS_WHOLE)) for name, share in shares]
    floors = [(name, value.numerator // value.denominator) for name, value in exact]
    leftover = total_grams - sum(grams for _, grams in floors)
    ranked = sorted(
        exact,
        key=lambda item: (
            -(item[1] - (item[1].numerator // item[1].denominator)),
            item[0],
        ),
    )
    bonus = {name for name, _ in ranked[:leftover]}
    return [(name, grams + (1 if name in bonus else 0)) for name, grams in floors]


def discount_bps_for(recycled_share_bps: int) -> int:
    """The eco-modulation fee discount for a recycled share."""
    share = require_bps(recycled_share_bps, "recycled share bps")
    for minimum, discount in DISCOUNT_TIERS:
        if share >= minimum:
            return discount
    raise AssertionError("unreachable: last tier starts at zero")


def fee_cents_for(placed_grams: int, rate_cents_per_kg: int, discount_bps: int) -> int:
    """Exact EPR fee: grams x rate-per-kg, discounted, rounded once.

    The whole computation stays a Fraction until the single final
    rounding, and it is always recomputed from the placed total,
    never accumulated per placement, so splitting one placement
    into two can never change the fee by a cent.
    """
    exact = Fraction(
        placed_grams * rate_cents_per_kg * (BPS_WHOLE - discount_bps),
        1000 * BPS_WHOLE,
    )
    return round_fraction(exact)


def weighted_score_bps(parts: list[tuple[int, int]]) -> int:
    """Exact weighted score from (weight bps, score bps) pairs.

    Weights must sum to exactly 10000; the numerator stays exact
    until the single presentation rounding.
    """
    if sum(weight for weight, _ in parts) != BPS_WHOLE:
        raise ValidationError("scorecard weights must sum to exactly 10000 bps")
    total = sum(
        (Fraction(weight * score, BPS_WHOLE) for weight, score in parts),
        Fraction(0),
    )
    return round_fraction(total)
