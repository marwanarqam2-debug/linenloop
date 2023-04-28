"""Pure optimisation maths for sourcing: stated plainly, tested exactly.

Every formula the sourcing round relies on lives here as a pure
function so it can be property-tested without a database:

* safety stock ``z * sigma * sqrt(lead)`` at a service level (the same
  approximation :mod:`linenloop.inventory_planning` uses, via
  :func:`linenloop.forecasting.service_z`);
* plan need covering lead time plus horizon, net of stock on hand and
  already on order, rounded up to whole packs and minimum orders;
* retroactive rebate tiers: the highest threshold the spend reaches
  sets one flat rate on the whole spend;
* min/max bands from lead-time demand plus safety stock, with the
  order-up-to level adding one review period of demand;
* the normal loss function for expected shortage per cycle, which is
  what prices stockout risk against holding cost;
* the VED x ABC policy matrix and the VMI compliance score.

Money is integer cents; rates are basis points. Floats appear only
inside demand statistics, and every quantity that leaves this module
is an integer.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass

from linenloop import validation as v
from linenloop.errors import ConflictError
from linenloop.forecasting import service_z

VED_CLASSES = ("V", "E", "D")
ABC_CLASSES = ("A", "B", "C")


def _check_demand(daily_mean: float, daily_stddev: float, lead_time_days: int) -> None:
    if daily_mean < 0 or daily_stddev < 0 or not math.isfinite(daily_mean + daily_stddev):
        raise ConflictError("demand mean and variation must be finite and not negative")
    v.require_int(lead_time_days, "lead time days", 0, 365)


def safety_stock(daily_stddev: float, lead_time_days: int, service_level_percent: int) -> int:
    """Safety stock in base units, rounded up; zero variation needs none."""
    _check_demand(0.0, daily_stddev, lead_time_days)
    z = service_z(service_level_percent)
    return math.ceil(z * daily_stddev * math.sqrt(lead_time_days))


def reorder_point(
    daily_mean: float, daily_stddev: float, lead_time_days: int, service_level_percent: int
) -> int:
    """Lead-time demand plus safety stock, rounded up."""
    _check_demand(daily_mean, daily_stddev, lead_time_days)
    lead_demand = daily_mean * lead_time_days
    safety = service_z(service_level_percent) * daily_stddev * math.sqrt(lead_time_days)
    return math.ceil(lead_demand + safety)


@dataclass(frozen=True)
class PlanQuantity:
    need_quantity: int
    packs: int
    order_quantity: int
    safety_stock: int
    reorder_point: int


def plan_quantity(
    daily_mean: float,
    daily_stddev: float,
    lead_time_days: int,
    horizon_days: int,
    on_hand: int,
    on_order: int,
    pack_quantity: int,
    min_order_quantity: int,
    service_level_percent: int = 95,
) -> PlanQuantity:
    """What to order so stock covers lead time plus the plan horizon.

    The target is demand over ``lead + horizon`` days plus safety
    stock; need is the target net of on-hand and on-order, floored at
    zero. Packs round the need up and respect the supplier minimum;
    a zero need orders zero packs (the minimum never manufactures an
    order nobody needs).
    """
    _check_demand(daily_mean, daily_stddev, lead_time_days)
    v.require_int(horizon_days, "horizon days", 1, 366)
    v.require_int(on_hand, "on hand", 0, 1000000000)
    v.require_int(on_order, "on order", 0, 1000000000)
    v.require_int(pack_quantity, "pack quantity", 1, 10000000)
    v.require_int(min_order_quantity, "minimum order quantity", 1, 1000000)
    safety = safety_stock(daily_stddev, lead_time_days, service_level_percent)
    target = math.ceil(daily_mean * (lead_time_days + horizon_days)) + safety
    need = max(0, target - on_hand - on_order)
    packs = max(math.ceil(need / pack_quantity), min_order_quantity) if need else 0
    return PlanQuantity(
        need_quantity=need,
        packs=packs,
        order_quantity=packs * pack_quantity,
        safety_stock=safety,
        reorder_point=reorder_point(
            daily_mean, daily_stddev, lead_time_days, service_level_percent
        ),
    )


def days_until(daily_mean: float, on_hand: int, floor_quantity: int) -> int:
    """Whole days until stock falls to ``floor_quantity`` at mean demand.

    Already at or below the floor is zero days; no demand at all is
    reported as a large sentinel by the caller, never infinity here:
    this returns ``-1`` so the caller must decide what it means.
    """
    if daily_mean < 0:
        raise ConflictError("daily mean must not be negative")
    if on_hand <= floor_quantity:
        return 0
    if daily_mean == 0:
        return -1
    return math.floor((on_hand - floor_quantity) / daily_mean)


@dataclass(frozen=True)
class RebateTier:
    threshold_cents: int
    rate_bps: int


def validate_tiers(tiers: list[RebateTier]) -> list[RebateTier]:
    """Tiers sorted by threshold; duplicates and falling rates refused.

    A higher threshold paying a lower rate is a contract nobody meant
    to sign, so it fails loudly instead of accruing the smaller rate.
    """
    seen: set[int] = set()
    for tier in tiers:
        v.require_int(tier.threshold_cents, "tier threshold", 0, 100000000000)
        v.require_int(tier.rate_bps, "tier rate bps", 0, 10000)
        if tier.threshold_cents in seen:
            raise ConflictError(f"duplicate rebate tier threshold {tier.threshold_cents}c")
        seen.add(tier.threshold_cents)
    ordered = sorted(tiers, key=lambda tier: tier.threshold_cents)
    for lower, higher in itertools.pairwise(ordered):
        if higher.rate_bps < lower.rate_bps:
            raise ConflictError(
                "rebate rate falls as spend rises:"
                f" {lower.rate_bps}bps at {lower.threshold_cents}c then"
                f" {higher.rate_bps}bps at {higher.threshold_cents}c"
            )
    return ordered


def rebate_for_spend(tiers: list[RebateTier], spend_cents: int) -> tuple[int, int]:
    """(rate_bps, rebate_cents) for a retroactive tier on total spend.

    The highest threshold reached sets one flat rate on the whole
    spend, floored to whole cents. Spend below every threshold earns
    nothing at a zero rate.
    """
    v.require_int(spend_cents, "spend", 0, 100000000000)
    rate = 0
    for tier in validate_tiers(tiers):
        if spend_cents >= tier.threshold_cents:
            rate = tier.rate_bps
    return rate, spend_cents * rate // 10000


def next_tier_gap(tiers: list[RebateTier], spend_cents: int) -> tuple[int, int] | None:
    """(extra spend to next tier, rebate at that tier) or ``None`` at top."""
    for tier in validate_tiers(tiers):
        if spend_cents < tier.threshold_cents:
            return tier.threshold_cents - spend_cents, tier.threshold_cents * tier.rate_bps // 10000
    return None


@dataclass(frozen=True)
class MinMax:
    min_quantity: int
    max_quantity: int
    safety_stock: int
    lead_time_demand: int


def min_max(
    daily_mean: float,
    daily_stddev: float,
    lead_time_days: int,
    review_days: int,
    service_level_percent: int,
) -> MinMax:
    """Service-level min/max: min is the reorder point, max adds a review.

    The band width is one review period of mean demand (at least one
    unit when there is any demand, so max never equals min for a part
    that moves), which bounds order frequency to the review cadence.
    """
    _check_demand(daily_mean, daily_stddev, lead_time_days)
    v.require_int(review_days, "review days", 1, 366)
    safety = safety_stock(daily_stddev, lead_time_days, service_level_percent)
    lead_demand = math.ceil(daily_mean * lead_time_days)
    minimum = reorder_point(daily_mean, daily_stddev, lead_time_days, service_level_percent)
    width = math.ceil(daily_mean * review_days)
    if daily_mean > 0:
        width = max(width, 1)
    return MinMax(
        min_quantity=minimum,
        max_quantity=minimum + width,
        safety_stock=safety,
        lead_time_demand=lead_demand,
    )


def normal_loss(z: float) -> float:
    """Standard normal loss L(z) = phi(z) - z * (1 - Phi(z)).

    Expected shortage per cycle is ``sigma_lead * L(z)`` where ``z``
    is how many lead-time standard deviations the safety stock holds.
    """
    phi = math.exp(-z * z / 2) / math.sqrt(2 * math.pi)
    cdf = 0.5 * (1 + math.erf(z / math.sqrt(2)))
    return phi - z * (1 - cdf)


@dataclass(frozen=True)
class BandCost:
    holding_cents_per_year: int
    stockout_cents_per_year: int
    total_cents_per_year: int
    expected_shortage_per_cycle_milli: int


def band_cost(
    daily_mean: float,
    daily_stddev: float,
    lead_time_days: int,
    min_quantity: int,
    max_quantity: int,
    unit_cost_cents: int,
    holding_rate_bps: int,
    stockout_cost_cents: int,
) -> BandCost:
    """Annual holding plus expected stockout cost of a min/max band.

    Holding prices average stock ``(min + max) / 2`` at the holding
    rate. Stockout prices expected shortage per replenishment cycle
    (normal loss at the band's implied z) times cycles per year
    (annual demand over band width) times the per-unit shortage cost.
    A band with no width or no demand has no cycles and no stockout
    term; zero variation means shortage only when min is below mean
    lead demand, priced deterministically.
    """
    _check_demand(daily_mean, daily_stddev, lead_time_days)
    v.require_int(min_quantity, "min quantity", 0, 1000000000)
    v.require_int(max_quantity, "max quantity", 0, 1000000000)
    if max_quantity < min_quantity:
        raise ConflictError("max quantity must not be below min quantity")
    v.require_int(unit_cost_cents, "unit cost", 0, 100000000)
    v.require_int(holding_rate_bps, "holding rate bps", 0, 10000)
    v.require_int(stockout_cost_cents, "stockout cost", 0, 100000000)
    average_stock = (min_quantity + max_quantity) / 2
    holding = round(average_stock * unit_cost_cents * holding_rate_bps / 10000)
    width = max_quantity - min_quantity
    annual_demand = daily_mean * 365
    shortage = 0.0
    if width > 0 and annual_demand > 0 and stockout_cost_cents > 0:
        sigma_lead = daily_stddev * math.sqrt(lead_time_days)
        mean_lead = daily_mean * lead_time_days
        if sigma_lead > 0:
            shortage = sigma_lead * normal_loss((min_quantity - mean_lead) / sigma_lead)
        else:
            shortage = max(0.0, mean_lead - min_quantity)
    cycles = annual_demand / width if width > 0 else 0.0
    stockout = round(cycles * shortage * stockout_cost_cents)
    return BandCost(
        holding_cents_per_year=holding,
        stockout_cents_per_year=stockout,
        total_cents_per_year=holding + stockout,
        expected_shortage_per_cycle_milli=round(shortage * 1000),
    )


# VED (vital/essential/desirable) crossed with ABC (value) sets the
# service target and review cadence: a vital cheap part (CV) still
# gets near-certain availability, an expensive desirable part (AD)
# gets lean stock and frequent review.
_MATRIX: dict[str, tuple[int, int, str]] = {
    "AV": (99, 7, "never stock out; expedite on breach"),
    "AE": (97, 14, "high availability, tight review"),
    "AD": (90, 14, "lean stock, frequent review"),
    "BV": (99, 14, "never stock out"),
    "BE": (95, 30, "standard service"),
    "BD": (85, 30, "lean stock"),
    "CV": (99, 30, "cheap insurance; hold generously"),
    "CE": (90, 60, "standard service, slow review"),
    "CD": (80, 90, "minimal stock; order on demand"),
}


def matrix_policy(abc_class: str, ved_class: str) -> dict[str, object]:
    """Service level, review days and strategy for one matrix cell."""
    abc = v.require_choice(abc_class, ("a", "b", "c"), "abc class").upper()
    ved = v.require_choice(ved_class, ("v", "e", "d"), "criticality").upper()
    service, review, strategy = _MATRIX[f"{abc}{ved}"]
    return {
        "cell": f"{abc}{ved}",
        "abc_class": abc,
        "criticality": ved,
        "service_level_percent": service,
        "review_days": review,
        "strategy": strategy,
    }


def vmi_score(
    on_hand: int, min_quantity: int, max_quantity: int, decided: int, rejected: int
) -> int:
    """Compliance score in basis points, 0..10000.

    Band position dominates: below min loses up to 6000bps scaled by
    shortfall relative to min, above max up to 3000bps scaled by
    excess relative to band width. Rejected proposals lose up to
    1000bps by their share of decided proposals. In band with no
    rejections scores a clean 10000.
    """
    v.require_int(on_hand, "on hand", 0, 1000000000)
    v.require_int(min_quantity, "min quantity", 0, 1000000000)
    v.require_int(max_quantity, "max quantity", 0, 1000000000)
    if max_quantity < min_quantity:
        raise ConflictError("max quantity must not be below min quantity")
    v.require_int(decided, "decided proposals", 0, 1000000)
    v.require_int(rejected, "rejected proposals", 0, 1000000)
    if rejected > decided:
        raise ConflictError("rejected proposals cannot exceed decided proposals")
    score = 10000
    if on_hand < min_quantity and min_quantity > 0:
        score -= round(6000 * (min_quantity - on_hand) / min_quantity)
    elif on_hand > max_quantity:
        width = max(max_quantity - min_quantity, 1)
        score -= min(3000, round(3000 * (on_hand - max_quantity) / width))
    if decided:
        score -= round(1000 * rejected / decided)
    return max(0, min(10000, score))
