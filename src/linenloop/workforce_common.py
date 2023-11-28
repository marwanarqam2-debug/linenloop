"""Shared workforce vocabulary and exact arithmetic.

Skills, bidding, overtime, payroll and absence all answer the same
small questions -- how senior is this person, what does a premium
minute cost, who ranks first and why -- and they must never disagree.
The answers live here once, as pure functions over plain values so the
fairness and optimisation rules can be property-tested without a
database. Money is integer USD cents, ratios are basis points, and
every division states its rounding rule (half up) in one place.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from linenloop import arithmetic
from linenloop import validation as v
from linenloop.db import Row
from linenloop.errors import ValidationError

# Skill levels are a five-point assessed scale, not a percentage:
# 1 supervised, 2 independent, 3 proficient, 4 coach, 5 assessor.
# Level 0 is never stored; it is how reports spell "does not hold it".
MIN_SKILL_LEVEL = 1
MAX_SKILL_LEVEL = 5
SKILL_CATEGORIES = ("machine", "quality", "driving", "safety", "supervision", "office", "other")
AWARD_POLICIES = ("fairness", "seniority", "preference")
ABSENCE_KINDS = ("sick", "unpaid", "parental", "training", "other")
# Bradford trigger bands in common HR use; a band is a prompt for a
# conversation, never an automatic sanction, so reports name it only.
BRADFORD_BANDS = ((400, "very_high"), (125, "high"), (50, "medium"), (0, "low"))


def div_round(numerator: int, denominator: int) -> int:
    """Integer division rounding half up; inputs are non-negative."""
    return arithmetic.div_round(numerator, denominator, "workforce")


# Basis-point ratios delegate to linenloop.arithmetic (one rounding rule).
bps_of = arithmetic.ratio_bps
share_bps = arithmetic.ratio_bps


def require_level(value: int, field: str = "skill level") -> int:
    return v.require_int(value, field, MIN_SKILL_LEVEL, MAX_SKILL_LEVEL)


def require_premium_bps(value: int, field: str = "premium basis points") -> int:
    # 0 = flat rate, 5000 = time-and-a-half, 10000 = double time.
    # Beyond double time is a data-entry error, not a premium.
    return v.require_int(value, field, 0, 10000)


def labour_cents(minutes: int, hourly_rate_cents: int) -> int:
    """Straight-time cost of ``minutes`` at an hourly rate, half up."""
    v.require_int(minutes, "minutes", 0, 10000000)
    v.require_int(hourly_rate_cents, "hourly rate cents", 0, 1000000)
    return div_round(minutes * hourly_rate_cents, 60)


def premium_cents(minutes: int, hourly_rate_cents: int, premium_bps: int) -> int:
    """Only the premium uplift on ``minutes``, never the base pay.

    Payroll lines carry base and premium separately so a payslip can
    show both; summing the two rounded parts is the stated total, so
    no cent appears or vanishes between the line and the export.
    """
    require_premium_bps(premium_bps)
    v.require_int(minutes, "minutes", 0, 10000000)
    v.require_int(hourly_rate_cents, "hourly rate cents", 0, 1000000)
    return div_round(minutes * hourly_rate_cents * premium_bps, 60 * 10000)


def contract_minutes(weekly_minutes: int, period_start: date, period_end: date) -> int:
    """Contract minutes pro-rated over an inclusive period.

    Mirrors ``roster.hours_summary`` exactly -- whole weeks plus the
    remainder at weekly/7, rounded down -- because payroll and the
    hours report disagreeing about the contract would be indefensible.
    """
    if period_end < period_start:
        raise ValidationError("period end must not be before period start")
    days = (period_end - period_start).days + 1
    return weekly_minutes * days // 7


def seniority_days(started_on: str | None, on: date) -> int:
    """Days of service at ``on``; unknown start reads as zero.

    Zero rather than an error: a missing start date must not bar a
    person from bidding, it only means they cannot win on seniority.
    A future start date also reads as zero, never negative seniority.
    """
    if not started_on:
        return 0
    return max(0, (on - date.fromisoformat(started_on)).days)


def bradford_factor(spells: int, days: int) -> int:
    """Bradford factor ``S^2 x D``: frequency hurts quadratically."""
    v.require_int(spells, "absence spells", 0, 10000)
    v.require_int(days, "absence days", 0, 100000)
    return spells * spells * days


def bradford_band(factor: int) -> str:
    v.require_int(factor, "Bradford factor", 0, 100000000)
    for floor, band in BRADFORD_BANDS:
        if factor >= floor:
            return band
    return "low"  # pragma: no cover - the zero floor always matches


def overlap_days(start: date, end: date, window_start: date, window_end: date) -> int:
    """Calendar days of ``[start, end]`` inside the window, clipped."""
    first, last = max(start, window_start), min(end, window_end)
    return max(0, (last - first).days + 1)


@dataclass(frozen=True)
class BidCandidate:
    """One eligible bidder, reduced to what ranking may look at.

    Eligibility (rest, leave, training, skill) is decided before a
    candidate exists; ranking never re-opens it, which is what makes
    "the algorithm never awards through a gate" testable.
    """

    staff_code: str
    preference_rank: int
    seniority_days: int
    recent_awards: int


def bid_sort_key(candidate: BidCandidate, policy: str) -> tuple[int, int, int, str]:
    """Deterministic ranking key for one award policy.

    Every policy ends in the staff code, so two runs over the same
    bids always agree and a tie is never settled by row order.
    Fairness rotates first (fewest recent awards), seniority honours
    service first, preference honours the bidder's own ranking first;
    the remaining criteria break ties in that documented order.
    """
    v.require_choice(policy, AWARD_POLICIES, "award policy")
    recent, preference = candidate.recent_awards, candidate.preference_rank
    seniority = -candidate.seniority_days
    if policy == "seniority":
        return (seniority, recent, preference, candidate.staff_code)
    if policy == "preference":
        return (preference, recent, seniority, candidate.staff_code)
    return (recent, preference, seniority, candidate.staff_code)


def rank_bidders(candidates: list[BidCandidate], policy: str) -> list[BidCandidate]:
    """Eligible bidders in award order under ``policy``."""
    codes = [candidate.staff_code for candidate in candidates]
    if len(set(codes)) != len(codes):
        raise ValidationError("a staff member cannot bid twice on one shift")
    return sorted(candidates, key=lambda candidate: bid_sort_key(candidate, policy))


def rank_reason(candidate: BidCandidate, policy: str) -> str:
    """The human sentence an award records for why this bidder ranked."""
    return (
        f"{policy}: {candidate.recent_awards} recent award(s), "
        f"preference {candidate.preference_rank}, "
        f"{candidate.seniority_days} day(s) seniority"
    )


@dataclass(frozen=True)
class CoverCandidate:
    """One person who could absorb extra minutes, with their tiers.

    Minutes up to the contract remainder are straight time; minutes
    beyond it earn the premium. Splitting a person into two priced
    segments is what makes cheapest-cover exact rather than greedy
    per person: a cheap person's overtime can cost more than a
    dearer person's straight time, and the segments see that.
    """

    staff_code: str
    hourly_rate_cents: int
    straight_minutes: int
    overtime_capacity: int


@dataclass(frozen=True)
class CoverSegment:
    staff_code: str
    minutes: int
    overtime_minutes: int
    unit_cost_numerator: int  # cents per hour x 10000, exact ordering


def _segments(candidate: CoverCandidate, premium_bps: int) -> list[CoverSegment]:
    rate = candidate.hourly_rate_cents
    segments: list[CoverSegment] = []
    if candidate.straight_minutes > 0:
        straight = CoverSegment(candidate.staff_code, candidate.straight_minutes, 0, rate * 10000)
        segments.append(straight)
    if candidate.overtime_capacity > 0:
        numerator = rate * (10000 + premium_bps)
        capacity = candidate.overtime_capacity
        segments.append(CoverSegment(candidate.staff_code, capacity, capacity, numerator))
    return segments


def allocate_cheapest_cover(
    candidates: list[CoverCandidate], needed_minutes: int, premium_bps: int
) -> tuple[dict[str, tuple[int, int]], int]:
    """Cheapest compliant cover for ``needed_minutes``.

    Returns ``({staff_code: (minutes, overtime_minutes)}, unfilled)``.
    Minutes are divisible, so taking priced segments cheapest-first
    is optimal, not a heuristic. Ties break on staff code, then
    straight before overtime, so the plan is reproducible. Capacity
    is a hard cap: shortfall is reported as unfilled, never bought
    by breaching a candidate's ceiling.
    """
    require_premium_bps(premium_bps)
    v.require_int(needed_minutes, "needed minutes", 0, 10000000)
    codes = [candidate.staff_code for candidate in candidates]
    if len(set(codes)) != len(codes):
        raise ValidationError("cover candidates must not repeat a staff member")
    segments: list[CoverSegment] = []
    for candidate in candidates:
        v.require_int(candidate.hourly_rate_cents, "hourly rate cents", 0, 1000000)
        v.require_int(candidate.straight_minutes, "straight minutes", 0, 10000000)
        v.require_int(candidate.overtime_capacity, "overtime capacity", 0, 10000000)
        segments.extend(_segments(candidate, premium_bps))
    segments.sort(key=lambda s: (s.unit_cost_numerator, s.staff_code, s.overtime_minutes))
    allocated: dict[str, tuple[int, int]] = {}
    remaining = needed_minutes
    for segment in segments:
        if remaining <= 0:
            break
        taken = min(segment.minutes, remaining)
        overtime = taken if segment.overtime_minutes else 0
        minutes, overtime_so_far = allocated.get(segment.staff_code, (0, 0))
        allocated[segment.staff_code] = (minutes + taken, overtime_so_far + overtime)
        remaining -= taken
    return allocated, remaining


def cover_cost_cents(
    minutes: int, overtime_minutes: int, hourly_rate_cents: int, premium_bps: int
) -> tuple[int, int, int]:
    """``(base, premium, total)`` cents for one person's allocation."""
    if overtime_minutes > minutes:
        raise ValidationError("overtime minutes cannot exceed allocated minutes")
    base = labour_cents(minutes, hourly_rate_cents)
    premium = premium_cents(overtime_minutes, hourly_rate_cents, premium_bps)
    return base, premium, base + premium


def gini_bps(values: list[int]) -> int:
    """Gini inequality of award counts in basis points; 0 is equal.

    Computed on sorted counts with integer arithmetic:
    ``G = (2 * sum(i * x_i)) / (n * sum(x)) - (n + 1) / n`` with
    1-based ``i``. An empty or all-zero distribution is perfectly
    equal by definition here, which keeps quiet periods at zero
    rather than dividing by nothing.
    """
    for value in values:
        v.require_int(value, "distribution value", 0, 10000000)
    total = sum(values)
    if not values or total == 0:
        return 0
    ordered = sorted(values)
    weighted = sum((index + 1) * value for index, value in enumerate(ordered))
    count = len(ordered)
    # Common denominator n*total keeps the subtraction exact.
    numerator = 2 * weighted * 10000 - (count + 1) * total * 10000
    return max(0, div_round(numerator, count * total)) if numerator > 0 else 0


def payroll_line_totals(lines: list[Row]) -> Row:
    """Column totals over payroll lines; one home for prep and export."""
    return {
        "staff_count": len(lines),
        "paid_minutes": sum(int(line["paid_minutes"]) for line in lines),
        "overtime_minutes": sum(int(line["overtime_minutes"]) for line in lines),
        "base_cents": sum(int(line["base_cents"]) for line in lines),
        "premium_cents": sum(int(line["premium_cents"]) for line in lines),
        "allowance_cents": sum(int(line["allowance_cents"]) for line in lines),
        "gross_cents": sum(int(line["gross_cents"]) for line in lines),
    }
