"""Monte Carlo simulation: loss and demand distributions, seeded.

Every trial draws from one named stream derived from the caller's seed,
so a distribution replays exactly and a colleague can rerun the number
behind a decision. Summaries report the percentiles planners actually
budget against (p90/p95 loss cost, value-at-risk) plus a confidence
interval for the mean, and the loss model also reports its analytic
mean and spread: a simulation whose mean disagrees with its own maths
is a bug, and the comparison is printed rather than left to trust.

Losses are modelled per piece-month as independent Bernoulli draws
with par replenished (lost pieces are replaced, so exposure stays at
par). Demand is a clipped normal or a lognormal matched to the stated
mean and stdev; clipping at zero is stated because it shifts the mean
up when the stdev is large relative to the mean.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from linenloop import validation as v
from linenloop.errors import ValidationError
from linenloop.sim_core import (
    RngStreams,
)
from linenloop.sim_stats import confidence_interval_milli, mean_milli, percentile, summary_stats

MAX_TRIALS = 200000
# Cap on total Bernoulli draws so a mistyped piece count cannot hang
# the CLI; 20M draws is seconds, and beyond that the analytic answer
# is the better tool anyway.
MAX_DRAWS = 20000000
DISTRIBUTIONS = ("normal", "lognormal")


@dataclass(frozen=True)
class TrialResult:
    """Raw trial values plus their summary; values stay for VaR reuse."""

    values: tuple[int, ...]
    seed: int
    summary: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {"seed": self.seed, "trials": len(self.values), **self.summary}


def summarise_trials(values: Sequence[int]) -> dict[str, Any]:
    """Percentiles, spread and a 95% CI for the mean, in milli-units."""
    if not values:
        raise ValidationError("cannot summarise zero trials")
    stats = summary_stats(list(values))
    low, high = confidence_interval_milli(list(values))
    stats["mean_ci95_low_milli"] = low
    stats["mean_ci95_high_milli"] = high
    stats["value_at_risk_95"] = percentile(list(values), 95)
    stats["expected_shortfall_95_milli"] = expected_shortfall_milli(values, 9500)
    return stats


def run_trials(trial: Callable[[random.Random], int], trials: int, seed: int) -> TrialResult:
    """Run ``trial(rng)`` ``trials`` times from one seeded stream."""
    v.require_int(trials, "trials", 1, MAX_TRIALS)
    rng = RngStreams(seed).stream("trials")
    values = tuple(int(trial(rng)) for _ in range(trials))
    return TrialResult(values=values, seed=seed, summary=summarise_trials(values))


def value_at_risk(values: Sequence[int], confidence_bps: int = 9500) -> int:
    """The loss level only ``10000 - confidence_bps`` of trials exceed."""
    v.require_int(confidence_bps, "confidence bps", 1, 10000)
    if not values:
        raise ValidationError("value at risk of an empty sample is undefined")
    percent = confidence_bps // 100
    return percentile(list(values), percent)


def expected_shortfall_milli(values: Sequence[int], confidence_bps: int = 9500) -> int:
    """Mean of trials at or beyond VaR, in milli-units.

    VaR says where the tail starts; shortfall says how bad it is once
    there, which is the number a reserve should be sized against.
    """
    threshold = value_at_risk(values, confidence_bps)
    tail = [value for value in values if value >= threshold]
    return mean_milli(tail)


def convergence(values: Sequence[int], tolerance_bps: int = 100) -> dict[str, Any]:
    """Is the running mean stable enough to trust the trial count?

    Checkpoints at quarters of the run: stable when every checkpoint
    from the halfway mark sits within ``tolerance_bps`` of the final
    mean. A zero final mean is stable only if every checkpoint is 0.
    """
    v.require_int(tolerance_bps, "tolerance bps", 0, 10000)
    if len(values) < 4:
        raise ValidationError("convergence needs at least 4 trials")
    checkpoints: list[dict[str, Any]] = []
    for fraction_bps in (2500, 5000, 7500, 10000):
        count = max(1, len(values) * fraction_bps // 10000)
        checkpoints.append(
            {
                "trials": count,
                "running_mean_milli": mean_milli(values[:count]),
            }
        )
    final = int(checkpoints[-1]["running_mean_milli"])
    stable = True
    for point in checkpoints[1:]:
        mean = int(point["running_mean_milli"])
        if final == 0:
            stable = stable and mean == 0
        elif abs(mean - final) * 10000 > abs(final) * tolerance_bps:
            stable = False
    return {
        "trials": len(values),
        "tolerance_bps": tolerance_bps,
        "checkpoints": checkpoints,
        "final_mean_milli": final,
        "stable": stable,
    }


def loss_simulation(
    pieces: int,
    monthly_loss_bps: int,
    replacement_cents: int,
    *,
    months: int = 12,
    trials: int = 2000,
    seed: int = 1,
) -> dict[str, Any]:
    """Distribution of loss cost over ``months`` for stock at a customer.

    Each piece-month is an independent Bernoulli draw at
    ``monthly_loss_bps``; lost pieces are replaced so exposure stays at
    ``pieces``. The analytic mean/variance of that binomial model ride
    along so the simulated mean can be checked against theory.
    """
    v.require_int(pieces, "pieces", 1, 1000000)
    v.require_int(monthly_loss_bps, "monthly loss bps", 0, 10000)
    v.require_int(replacement_cents, "replacement cents", minimum=0)
    v.require_int(months, "months", 1, 120)
    v.require_int(trials, "trials", 1, MAX_TRIALS)
    probability = monthly_loss_bps / 10000
    # Geometric-gap sampling costs about one draw per expected loss,
    # so the cap is on expected draws, not piece-months.
    expected_draws = trials * (pieces * months * probability + 1)
    if expected_draws > MAX_DRAWS:
        raise ValidationError(
            "loss simulation exceeds the draw cap; reduce pieces, months or trials"
        )

    exposures = pieces * months

    def trial(rng: random.Random) -> int:
        # Exact binomial via geometric gaps between losses: the gap
        # to the next loss is geometric(p), so a trial costs one draw
        # per loss instead of one per piece-month, with the identical
        # distribution (and far fewer draws at realistic loss rates).
        if probability == 0:
            return 0
        if probability == 1:
            return exposures * replacement_cents
        log_survival = math.log1p(-probability)
        lost = 0
        position = -1
        while True:
            gap = int(math.log1p(-rng.random()) / log_survival)
            position += gap + 1
            if position >= exposures:
                return lost * replacement_cents
            lost += 1

    result = run_trials(trial, trials, seed)
    analytic_mean_cents = exposures * probability * replacement_cents
    analytic_stdev_cents = (
        math.sqrt(exposures * probability * (1 - probability)) * replacement_cents
    )
    summary = result.to_dict()
    summary.update(
        {
            "kind": "loss",
            "pieces": pieces,
            "monthly_loss_bps": monthly_loss_bps,
            "replacement_cents": replacement_cents,
            "months": months,
            "analytic_mean_cents": round(analytic_mean_cents),
            "analytic_stdev_cents": round(analytic_stdev_cents),
            "expected_pieces_lost_milli": round(exposures * probability * 1000),
            "convergence": convergence(result.values),
        }
    )
    return summary


def demand_simulation(
    mean_per_day: int,
    stdev_per_day: int,
    *,
    days: int = 30,
    trials: int = 2000,
    seed: int = 1,
    distribution: str = "normal",
) -> dict[str, Any]:
    """Distribution of total demand over ``days`` (pieces or grams).

    Normal draws clip at zero; lognormal parameters are matched to the
    stated mean/stdev so both distributions answer the same question
    with different tail shapes. The analytic total mean is reported;
    for the clipped normal the simulated mean legitimately exceeds it
    when stdev approaches the mean, which the gap makes visible.
    """
    v.require_int(mean_per_day, "mean per day", 0, 10**12)
    v.require_int(stdev_per_day, "stdev per day", 0, 10**12)
    v.require_int(days, "days", 1, 3660)
    v.require_int(trials, "trials", 1, MAX_TRIALS)
    distribution = v.require_choice(distribution, DISTRIBUTIONS, "distribution")
    if days * trials > MAX_DRAWS:
        raise ValidationError("demand simulation exceeds the draw cap; reduce days/trials")
    if distribution == "lognormal" and mean_per_day == 0:
        raise ValidationError("lognormal demand needs a positive mean")

    if distribution == "lognormal":
        variance_ratio = (stdev_per_day / mean_per_day) ** 2 if mean_per_day else 0.0
        sigma = math.sqrt(math.log1p(variance_ratio))
        mu = math.log(mean_per_day) - sigma**2 / 2
    else:
        sigma = 0.0
        mu = 0.0

    def trial(rng: random.Random) -> int:
        total = 0
        for _ in range(days):
            if distribution == "lognormal":
                total += round(rng.lognormvariate(mu, sigma))
            else:
                total += max(0, round(rng.gauss(mean_per_day, stdev_per_day)))
        return total

    result = run_trials(trial, trials, seed)
    summary = result.to_dict()
    summary.update(
        {
            "kind": "demand",
            "distribution": distribution,
            "mean_per_day": mean_per_day,
            "stdev_per_day": stdev_per_day,
            "days": days,
            "analytic_mean_total": mean_per_day * days,
            "analytic_stdev_total": round(stdev_per_day * math.sqrt(days)),
            "convergence": convergence(result.values),
        }
    )
    return summary


def uniform_check(trials: int = 4000, seed: int = 1, scale: int = 1000) -> dict[str, Any]:
    """Sanity distribution: uniform 0..scale, mean scale/2 analytically.

    Exists so operators (and tests) can verify the trial machinery
    against a distribution whose answer is known exactly.
    """
    v.require_int(scale, "scale", 1, 10**9)
    result = run_trials(lambda rng: rng.randint(0, scale), trials, seed)
    summary = result.to_dict()
    summary.update(
        {
            "kind": "uniform",
            "scale": scale,
            "analytic_mean_milli": scale * 500,
            "convergence": convergence(result.values),
        }
    )
    return summary
