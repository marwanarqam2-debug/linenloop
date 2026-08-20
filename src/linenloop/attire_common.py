"""Shared vocabulary and exact arithmetic for the attire round.

Retail II is the hire counter, not the laundrette: fashion rental,
costume hire and workwear retail fitting. A garment is one physical
piece with a size, a condition grade, a daily rental value and a
replacement value; an ensemble is a costume set whose required
pieces must all be present and fit before dispatch. Bookings reserve
a garment (or every piece of an ensemble) for an inclusive date
range, and the cleaning buffer after each hire is part of the
reservation, so the next customer never inherits a garment that is
still in the wash. Deposits are a ledger -- held, applied, refunded,
forfeited -- never a single mutable balance somebody can nudge.
Late fees accrue per day and stop at replacement value, because
charging more than the garment is worth is a sale, not a fee.
Damage is graded in basis points of replacement value and approved
by a second person above a threshold. Members carry a tier discount
in basis points and rental credits in exact cents. Peak seasons
uplift the daily rate within a guardrail. Money is integer USD
cents, ratios are basis points, dates decisions depend on are
explicit, and nothing here wraps the shared record shapes: entity
modules import those directly from :mod:`linenloop.records`.
"""

from __future__ import annotations

from datetime import date, timedelta

from linenloop import validation as v
from linenloop.arithmetic import BPS_WHOLE, bps_amount, ratio_bps
from linenloop.errors import ConflictError, ValidationError
from linenloop.validation import bps_checker, cents_checker, count_checker

__all__ = [
    "BPS_WHOLE",
    "CATEGORIES",
    "CHILD_TABLES",
    "CONDITIONS",
    "DAMAGE_BPS",
    "DAMAGE_GRADES",
    "DAMAGE_SECOND_PERSON_CENTS",
    "FITTING_KINDS",
    "FITTING_SLOTS",
    "MAX_BUFFER_DAYS",
    "MAX_HIRE_DAYS",
    "MAX_UPLIFT_BPS",
    "TIERS",
    "TIER_CREDITS_CENTS",
    "TIER_DISCOUNT_BPS",
    "bps_amount",
    "category",
    "condition",
    "damage_charge_cents",
    "hire_days",
    "late_fee_cents",
    "party_code",
    "price_hire",
    "ratio_bps",
    "require_bps",
    "require_cents",
    "require_count",
    "require_date_order",
    "tier",
    "worse_condition",
]

CHILD_TABLES = frozenset({"attire_ensemble_pieces", "attire_deposit_entries"})
MAX_CENTS = 10**12
CATEGORIES = ("dress", "suit", "costume", "workwear", "formal", "accessory")
# Best to worst; index order is the downgrade ladder damage walks.
CONDITIONS = ("pristine", "excellent", "good", "fair", "poor")
TIERS = ("standard", "silver", "gold", "platinum")
# Tier terms are policy, fixed here so a member row snapshots them
# and a later policy change never reprices an existing member.
TIER_DISCOUNT_BPS = {"standard": 0, "silver": 500, "gold": 1000, "platinum": 1500}
TIER_CREDITS_CENTS = {"standard": 0, "silver": 2_500, "gold": 7_500, "platinum": 20_000}
DAMAGE_GRADES = ("minor", "moderate", "major", "write_off")
DAMAGE_BPS = {"minor": 500, "moderate": 1500, "major": 4000, "write_off": BPS_WHOLE}
# Above this charge the assessor cannot also be the approver.
DAMAGE_SECOND_PERSON_CENTS = 25_000
FITTING_KINDS = ("workwear", "costume", "formal")
FITTING_SLOTS = ("morning", "midday", "afternoon", "evening")
# One fitter can honestly fit four wearers a day, one per slot.
FITS_PER_FITTER_DAY = len(FITTING_SLOTS)
MAX_HIRE_DAYS = 90
MAX_BUFFER_DAYS = 7
# Peak uplift guardrail: half again the daily rate, never more.
MAX_UPLIFT_BPS = 5000
# Late fee per day as a share of replacement value, capped in total
# at replacement value itself (see late_fee_cents).
LATE_DAY_BPS = 1000
ALTERATION_KINDS = ("hem", "taper", "waist", "sleeve", "repair", "other")
CLEANING_KINDS = ("standard", "deep", "costume")
OPEN_BOOKING_STATUSES = ("reserved", "confirmed", "dispatched")

require_cents = cents_checker(MAX_CENTS, 0)
require_count = count_checker()
require_bps = bps_checker(BPS_WHOLE)


def party_code(value: str, field: str) -> str:
    """A customer, fitter, tailor or employer reference as a code."""
    return v.require_code(value, field)


def category(value: str, *, allow_all: bool = False) -> str:
    """One garment category; seasons may also span ``all``."""
    choices = (*CATEGORIES, "all") if allow_all else CATEGORIES
    return v.require_choice(value, choices, "category")


def condition(value: str) -> str:
    return v.require_choice(value, CONDITIONS, "condition grade")


def tier(value: str) -> str:
    return v.require_choice(value, TIERS, "membership tier")


def require_date_order(earlier: date, later: date, earlier_field: str, later_field: str) -> None:
    """Refuse a reversed date pair, naming both fields."""
    if later < earlier:
        raise ValidationError(f"{later_field} must not be before {earlier_field}")


def hire_days(starts_on: date, ends_on: date) -> int:
    """Inclusive hire length; both the first and last day are paid.

    A same-day hire is one day, not zero: the garment leaves the
    rail, is worn, and comes back needing cleaning either way.
    """
    require_date_order(starts_on, ends_on, "starts on", "ends on")
    days = (ends_on - starts_on).days + 1
    if days > MAX_HIRE_DAYS:
        raise ValidationError(f"hire of {days} days exceeds the {MAX_HIRE_DAYS}-day maximum")
    return days


def price_hire(
    daily_rate_cents: int,
    days: int,
    uplift_bps: int,
    discount_bps: int,
    credits_requested_cents: int,
    credits_balance_cents: int,
) -> dict[str, int]:
    """Exact hire price: base, peak uplift, tier discount, credits.

    The order is the contract. Uplift applies to the base, the
    member discount applies to the uplifted gross (a peak-season
    member still saves on the peak price), and credits settle what
    remains -- never more than the balance, never more than the
    bill, so the net can reach zero but never go negative. Asking
    to spend more credits than the balance is refused, not trimmed:
    a silent trim would hide a membership problem at the till.
    """
    require_cents(daily_rate_cents, "daily rate", 1)
    require_count(days, "hire days", 1, MAX_HIRE_DAYS)
    require_bps(uplift_bps, "peak uplift basis points", MAX_UPLIFT_BPS)
    require_bps(discount_bps, "discount basis points")
    require_cents(credits_requested_cents, "credits requested")
    require_cents(credits_balance_cents, "credits balance")
    if credits_requested_cents > credits_balance_cents:
        raise ConflictError(
            f"credits requested {credits_requested_cents} exceed the member"
            f" balance {credits_balance_cents}"
        )
    base = daily_rate_cents * days
    uplift = bps_amount(base, uplift_bps)
    gross = base + uplift
    discount = bps_amount(gross, discount_bps)
    credits_used = min(credits_requested_cents, gross - discount)
    return {
        "days": days,
        "base_cents": base,
        "uplift_cents": uplift,
        "gross_cents": gross,
        "discount_cents": discount,
        "credits_used_cents": credits_used,
        "net_cents": gross - discount - credits_used,
    }


def late_fee_cents(late_days: int, replacement_cents: int) -> int:
    """Per-day late fee, capped at replacement value exactly.

    Each late day costs a tenth of replacement value; once the fee
    would buy the garment outright it stops growing, because past
    that point the honest conversation is a sale or a write-off.
    """
    require_count(late_days, "late days", 0, 3650)
    require_cents(replacement_cents, "replacement value", 1)
    per_day = bps_amount(replacement_cents, LATE_DAY_BPS)
    return min(late_days * per_day, replacement_cents)


def damage_charge_cents(grade: str, replacement_cents: int) -> int:
    """Graded damage charge as basis points of replacement value."""
    checked = v.require_choice(grade, DAMAGE_GRADES, "damage grade")
    require_cents(replacement_cents, "replacement value", 1)
    return bps_amount(replacement_cents, DAMAGE_BPS[checked])


def worse_condition(current: str, grade: str) -> str:
    """The condition a garment drops to after approved damage.

    Minor damage costs one rung, moderate two, major lands at poor
    (off the hire rail until repaired), and a write-off is poor and
    retired by the caller. Condition never improves here: cleaning
    and repair are separate, evidenced acts.
    """
    checked = condition(current)
    steps = {"minor": 1, "moderate": 2, "major": len(CONDITIONS), "write_off": len(CONDITIONS)}
    index = min(CONDITIONS.index(checked) + steps[grade], len(CONDITIONS) - 1)
    return CONDITIONS[index]


def buffered_end(ends_on: date, buffer_days: int) -> date:
    """Last day a hire blocks the rail, cleaning buffer included."""
    require_count(buffer_days, "cleaning buffer days", 0, MAX_BUFFER_DAYS)
    return ends_on + timedelta(days=buffer_days)


def ranges_conflict(
    a_start: date, a_end: date, a_buffer: int, b_start: date, b_end: date, b_buffer: int
) -> bool:
    """True when two hires of one garment collide, buffers included.

    Each hire blocks through its buffered end, so a booking that
    starts inside the previous hire's cleaning window conflicts
    exactly as one that starts during the hire itself.
    """
    return a_start <= buffered_end(b_end, b_buffer) and b_start <= buffered_end(a_end, a_buffer)
