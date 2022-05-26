"""Acceptance sampling: AQL-style plans for inspected linen lots.

A plan is derived, not looked up from a copied table: the sample size
follows the lot-size bands of general inspection practice, and the
accept number is the largest defect count whose probability of occurring
at the AQL defect rate is still at least 95% -- so a lot exactly at the
acceptable quality level is accepted nineteen times in twenty. The
operating-characteristic helpers use the exact hypergeometric
distribution, because a sample drawn without replacement from a finite
lot is not a binomial trial when the sample is a large share of the lot.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from linenloop.errors import ValidationError

# Lot-size bands -> sample size (general inspection, normal severity).
# The last band caps the sample; inspecting more than 500 pieces by hand
# stops being sampling and becomes sorting.
_BANDS: tuple[tuple[int, int], ...] = (
    (15, 5),
    (25, 8),
    (50, 13),
    (90, 20),
    (150, 32),
    (280, 50),
    (500, 80),
    (1200, 125),
    (3200, 200),
    (10000, 315),
    (35000, 500),
)
AQL_LEVELS_BPS = (65, 100, 150, 250, 400, 650)


@dataclass(frozen=True)
class SamplingPlan:
    lot_size: int
    sample_size: int
    accept_number: int
    reject_number: int
    aql_basis_points: int

    def decide(self, defects_found: int) -> str:
        if defects_found < 0:
            raise ValidationError("defects found must not be negative")
        if defects_found > self.sample_size:
            raise ValidationError(
                f"defects found {defects_found} exceeds the sample of {self.sample_size}"
            )
        return "accept" if defects_found <= self.accept_number else "reject"


def sample_size_for_lot(lot_size: int) -> int:
    if lot_size <= 0:
        raise ValidationError("lot size must be positive")
    for ceiling, sample in _BANDS:
        if lot_size <= ceiling:
            return min(sample, lot_size)
    return min(500, lot_size)


def _binomial_cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def accept_number(sample_size: int, aql_basis_points: int) -> int:
    """Largest Ac with P(defects <= Ac at the AQL) >= 0.95."""
    if sample_size <= 0:
        raise ValidationError("sample size must be positive")
    if aql_basis_points not in AQL_LEVELS_BPS:
        allowed = ", ".join(str(level) for level in AQL_LEVELS_BPS)
        raise ValidationError(f"AQL must be one of {allowed} basis points")
    p = aql_basis_points / 10000
    chosen = 0
    for candidate in range(sample_size + 1):
        if _binomial_cdf(candidate, sample_size, p) >= 0.95:
            chosen = candidate
            break
    else:  # pragma: no cover - cdf(sample) is always 1
        chosen = sample_size
    return chosen


def plan_for_lot(lot_size: int, aql_basis_points: int = 250) -> SamplingPlan:
    sample = sample_size_for_lot(lot_size)
    accept = accept_number(sample, aql_basis_points)
    return SamplingPlan(
        lot_size=lot_size,
        sample_size=sample,
        accept_number=accept,
        reject_number=accept + 1,
        aql_basis_points=aql_basis_points,
    )


def probability_accept(plan: SamplingPlan, defectives_in_lot: int) -> float:
    """Exact P(accept) drawing the sample without replacement."""
    if defectives_in_lot < 0 or defectives_in_lot > plan.lot_size:
        raise ValidationError("defectives in lot must be between 0 and the lot size")
    good = plan.lot_size - defectives_in_lot
    total = math.comb(plan.lot_size, plan.sample_size)
    favourable = 0
    for defects in range(plan.accept_number + 1):
        if defects <= defectives_in_lot and plan.sample_size - defects <= good:
            favourable += math.comb(defectives_in_lot, defects) * math.comb(
                good, plan.sample_size - defects
            )
    return favourable / total


def oc_curve(plan: SamplingPlan, defect_rates_bps: tuple[int, ...]) -> list[dict[str, float]]:
    """Acceptance probability at each defect rate, for plan comparison."""
    points: list[dict[str, float]] = []
    for rate in defect_rates_bps:
        if rate < 0 or rate > 10000:
            raise ValidationError("defect rate must be between 0 and 10000 basis points")
        defectives = round(plan.lot_size * rate / 10000)
        points.append(
            {
                "defect_rate_bps": float(rate),
                "defectives_in_lot": float(defectives),
                "probability_accept": round(probability_accept(plan, defectives), 6),
            }
        )
    return points


def producer_risk(plan: SamplingPlan) -> float:
    """P(reject a lot exactly at the AQL); by construction at most 5%."""
    defectives = round(plan.lot_size * plan.aql_basis_points / 10000)
    return 1 - probability_accept(plan, defectives)


def consumer_risk(plan: SamplingPlan, limiting_quality_bps: int) -> float:
    """P(accept a lot at the limiting quality, worse than the AQL)."""
    if limiting_quality_bps <= plan.aql_basis_points:
        raise ValidationError("limiting quality must be worse than the AQL")
    defectives = round(plan.lot_size * limiting_quality_bps / 10000)
    return probability_accept(plan, defectives)
