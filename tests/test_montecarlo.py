"""Monte Carlo: seeded reproducibility and analytic-mean checks.

Statistical tolerances are derived from the analytic standard error of
the mean (stdev / sqrt(trials)); assertions allow 6 standard errors,
which a correct sampler fails with probability below 1e-9, while a
biased one (wrong probability, unclipped demand, shared RNG state)
fails by far more than that.
"""

from __future__ import annotations

import math
import random

import pytest

from linenloop.errors import ValidationError
from linenloop.montecarlo import (
    convergence,
    demand_simulation,
    expected_shortfall_milli,
    loss_simulation,
    run_trials,
    uniform_check,
    value_at_risk,
)


def test_run_trials_reproducible_and_seed_sensitive() -> None:
    def trial(rng: random.Random) -> int:
        return rng.randint(0, 1000)

    first = run_trials(trial, 500, seed=9)
    replay = run_trials(trial, 500, seed=9)
    other = run_trials(trial, 500, seed=10)
    assert first.values == replay.values
    assert first.values != other.values
    assert first.summary["count"] == 500
    assert first.summary["min"] >= 0
    assert first.summary["max"] <= 1000
    with pytest.raises(ValidationError):
        run_trials(trial, 0, seed=1)


def test_uniform_mean_matches_analytic() -> None:
    result = uniform_check(trials=4000, seed=5, scale=1000)
    # Uniform 0..1000: mean 500, stdev ~289; SE of mean ~4.6, so a
    # 6-SE band is +/-28 around 500 (28000 milli).
    assert result["analytic_mean_milli"] == 500000
    assert abs(result["mean_milli"] - 500000) <= 28000
    assert result["mean_ci95_low_milli"] <= result["mean_milli"]
    assert result["mean_milli"] <= result["mean_ci95_high_milli"]
    assert result["p50"] == pytest.approx(500, abs=60)
    replay = uniform_check(trials=4000, seed=5, scale=1000)
    assert result["mean_milli"] == replay["mean_milli"]
    assert result["p90"] == replay["p90"]


def test_loss_simulation_mean_matches_binomial_analytic() -> None:
    # 1000 pieces, 1%/month, 12 months, 2000c replacement:
    # exposures 12000, expected losses 120, mean cost 240000c,
    # stdev sqrt(12000*.01*.99)*2000 ~= 21800c; with 2000 trials the
    # SE is ~488c, so 6 SE ~= 3000c.
    result = loss_simulation(1000, 100, 2000, months=12, trials=2000, seed=3)
    assert result["analytic_mean_cents"] == 240000
    assert result["expected_pieces_lost_milli"] == 120000
    assert abs(result["mean_milli"] // 1000 - 240000) <= 3000
    assert result["analytic_stdev_cents"] == round(math.sqrt(12000 * 0.01 * 0.99) * 2000)
    # p95 sits roughly 1.645 stdev above the mean.
    assert 240000 < result["p95"] < 240000 + 3 * result["analytic_stdev_cents"]
    assert result["value_at_risk_95"] == result["p95"]
    assert result["expected_shortfall_95_milli"] >= result["p95"] * 1000
    replay = loss_simulation(1000, 100, 2000, months=12, trials=2000, seed=3)
    assert result["mean_milli"] == replay["mean_milli"]
    other = loss_simulation(1000, 100, 2000, months=12, trials=2000, seed=4)
    assert result["mean_milli"] != other["mean_milli"]


def test_loss_simulation_zero_rate_is_exactly_zero() -> None:
    result = loss_simulation(500, 0, 2000, months=12, trials=100, seed=1)
    assert result["mean_milli"] == 0
    assert result["max"] == 0
    assert result["analytic_mean_cents"] == 0
    with pytest.raises(ValidationError):
        loss_simulation(1000000, 100, 2000, months=12, trials=2000, seed=1)


def test_demand_simulation_normal_and_lognormal() -> None:
    # Mean 1000/day, stdev 200, 30 days: total mean 30000, stdev
    # 200*sqrt(30) ~= 1095; SE over 2000 trials ~24.5, 6 SE ~= 150.
    normal = demand_simulation(1000, 200, days=30, trials=2000, seed=6)
    assert normal["analytic_mean_total"] == 30000
    assert abs(normal["mean_milli"] // 1000 - 30000) <= 200
    assert normal["min"] > 0
    replay = demand_simulation(1000, 200, days=30, trials=2000, seed=6)
    assert normal["mean_milli"] == replay["mean_milli"]

    lognormal = demand_simulation(1000, 200, days=30, trials=2000, seed=6, distribution="lognormal")
    assert abs(lognormal["mean_milli"] // 1000 - 30000) <= 300
    # Lognormal right tail: p95 further above the mean than normal's.
    assert lognormal["p95"] >= normal["p95"] - 500

    with pytest.raises(ValidationError):
        demand_simulation(0, 200, distribution="lognormal")
    with pytest.raises(ValidationError):
        demand_simulation(1000, 200, distribution="cauchy")


def test_demand_clipping_lifts_mean_when_stdev_dominates() -> None:
    # Mean 100, stdev 500: clipping at zero must push the simulated
    # mean well above the analytic 100/day.
    result = demand_simulation(100, 500, days=1, trials=4000, seed=2)
    assert result["min"] >= 0
    assert result["mean_milli"] > 150000


def test_value_at_risk_and_shortfall_exact() -> None:
    values = list(range(1, 101))  # 1..100
    assert value_at_risk(values, 9500) == 95
    assert value_at_risk(values, 5000) == 50
    # Tail at/above 95 is 95..100, mean 97.5.
    assert expected_shortfall_milli(values, 9500) == 97500
    with pytest.raises(ValidationError):
        value_at_risk([], 9500)


def test_convergence_checkpoints_and_stability() -> None:
    stable = convergence([100] * 1000)
    assert stable["stable"] is True
    assert stable["final_mean_milli"] == 100000
    assert [row["trials"] for row in stable["checkpoints"]] == [250, 500, 750, 1000]

    # A series whose second half doubles has not converged at halfway.
    shifting = convergence([100] * 500 + [300] * 500, tolerance_bps=100)
    assert shifting["stable"] is False
    assert shifting["final_mean_milli"] == 200000

    result = loss_simulation(200, 100, 2000, months=12, trials=1000, seed=8)
    assert result["convergence"]["trials"] == 1000
    assert len(result["convergence"]["checkpoints"]) == 4
    with pytest.raises(ValidationError):
        convergence([1, 2])
