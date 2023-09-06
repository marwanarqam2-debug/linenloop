"""Exact known-value tests for the from-scratch statistics.

Every expected number here is hand-computed or a textbook constant
(z_0.975, t_0.975,10), never copied from the implementation's output
without an independent derivation in the comment.
"""

from __future__ import annotations

import math

import pytest

from linenloop.analytics_inference import (
    power_mean,
    power_proportion,
    sample_size_mean,
    sample_size_proportion,
    two_proportion_z,
    welch_t,
)
from linenloop.analytics_metrics import auc, confusion, log_loss, sigmoid
from linenloop.analytics_stats import (
    ewma_limits,
    ewma_series,
    iqr_fences,
    mad,
    mean,
    median,
    modified_zscores,
    normal_cdf,
    normal_ppf,
    ols,
    pearson,
    quantile,
    regularised_beta,
    stdev,
    t_cdf,
    t_ppf,
    variance,
)
from linenloop.errors import ValidationError


def test_mean_variance_stdev() -> None:
    # Classic textbook set: mean 5, squared deviations sum to 32.
    values = [2, 4, 4, 4, 5, 5, 7, 9]
    assert mean(values) == 5.0
    assert variance(values, sample=False) == 4.0
    assert stdev(values, sample=False) == 2.0
    assert variance(values) == pytest.approx(32 / 7)


def test_quantile_median_mad() -> None:
    assert quantile(list(range(1, 11)), 0.25) == 3.25
    assert quantile(list(range(1, 11)), 0.75) == 7.75
    assert median([1, 1, 2, 2, 4, 6, 9]) == 2.0
    # Absolute deviations [1,1,0,0,2,4,7] have median 1.
    assert mad([1, 1, 2, 2, 4, 6, 9]) == 1.0
    assert quantile([5], 0.9) == 5.0


def test_modified_zscores() -> None:
    scores = modified_zscores([1, 1, 2, 2, 4, 6, 9])
    assert scores[-1] == pytest.approx(0.6745 * 7)  # (9-2)/MAD * 0.6745
    assert scores[2] == 0.0
    with pytest.raises(ValidationError, match="MAD is zero"):
        modified_zscores([3, 3, 3, 3, 9])


def test_iqr_fences() -> None:
    fences = iqr_fences([1, 2, 3, 4, 5, 6, 7, 100])
    assert (fences.q1, fences.median, fences.q3) == (2.75, 4.5, 6.25)
    assert fences.iqr == 3.5
    assert fences.upper == 11.5
    assert fences.lower == -2.5


def test_ewma_series_and_limits() -> None:
    assert ewma_series([10, 12, 14], 0.5) == [10.0, 11.0, 12.5]
    limits = ewma_limits(100.0, 10.0, 0.3, 3.0, 50)
    # Step 1 factor is sqrt(0.3/1.7 * (1-0.7^2)) = sqrt(0.09) = 0.3.
    assert limits[0] == (91.0, 109.0)
    # Steady state margin: 3*10*sqrt(0.3/1.7) = 12.603...
    assert limits[-1][1] == pytest.approx(100 + 30 * math.sqrt(0.3 / 1.7), abs=1e-6)
    assert limits[0][1] < limits[1][1] < limits[-1][1]


def test_normal_distribution() -> None:
    assert normal_cdf(0) == 0.5
    assert normal_cdf(1.959963984540054) == pytest.approx(0.975, abs=1e-9)
    assert normal_ppf(0.975) == pytest.approx(1.959963984540054, abs=1e-9)
    assert normal_ppf(0.5) == pytest.approx(0.0, abs=1e-12)
    with pytest.raises(ValidationError):
        normal_ppf(1.0)


def test_t_distribution_and_beta() -> None:
    assert regularised_beta(0.5, 2, 2) == pytest.approx(0.5)
    assert regularised_beta(0.0, 2, 2) == 0.0
    assert t_cdf(0, 10) == 0.5
    # Textbook critical value t_{0.975, 10} = 2.228139.
    assert t_ppf(0.975, 10) == pytest.approx(2.228139, abs=1e-6)
    assert t_cdf(2.228139, 10) == pytest.approx(0.975, abs=1e-6)
    assert t_cdf(-2.228139, 10) == pytest.approx(0.025, abs=1e-6)


def test_pearson() -> None:
    assert pearson([1, 2, 3], [2, 4, 6]) == pytest.approx(1.0)
    assert pearson([1, 2, 3], [6, 4, 2]) == pytest.approx(-1.0)
    with pytest.raises(ValidationError, match="constant"):
        pearson([1, 1, 1], [2, 4, 6])


def test_ols_exact() -> None:
    # x=1..5, y=2,4,5,4,5: slope 6/10, intercept 2.2, SSE 2.4, SST 6.
    fit = ols([1, 2, 3, 4, 5], [2, 4, 5, 4, 5])
    assert fit.slope == pytest.approx(0.6)
    assert fit.intercept == pytest.approx(2.2)
    assert fit.r_squared == pytest.approx(0.6)
    assert fit.residual_se == pytest.approx(math.sqrt(0.8))
    assert fit.slope_se == pytest.approx(math.sqrt(0.08))
    assert fit.slope_t == pytest.approx(0.6 / math.sqrt(0.08))
    assert fit.slope_p == pytest.approx(0.124, abs=0.001)
    assert fit.slope_ci_low < 0.6 < fit.slope_ci_high


def test_ols_perfect_and_degenerate() -> None:
    fit = ols([1, 2, 3, 4], [3, 5, 7, 9])
    assert fit.slope == 2.0
    assert fit.r_squared == 1.0
    assert fit.slope_p == 0.0
    assert fit.slope_ci_low == fit.slope_ci_high == 2.0
    with pytest.raises(ValidationError, match="x never varies"):
        ols([2, 2, 2], [1, 2, 3])
    with pytest.raises(ValidationError, match="y never varies"):
        ols([1, 2, 3], [4, 4, 4])
    with pytest.raises(ValidationError, match="at least 3"):
        ols([1, 2], [1, 2])


def test_auc_rank_method_and_ties() -> None:
    # Positive scores 0.35/0.8 vs negatives 0.1/0.4: 3 of 4 pairs win.
    assert auc([0.1, 0.4, 0.35, 0.8], [0, 0, 1, 1]) == 0.75
    assert auc([0.5, 0.5, 0.5], [0, 1, 1]) == 0.5
    assert auc([0.1, 0.9], [0, 1]) == 1.0
    with pytest.raises(ValidationError, match="one class"):
        auc([0.1, 0.2], [1, 1])


def test_confusion_and_log_loss() -> None:
    matrix = confusion([0.9, 0.8, 0.4, 0.1], [1, 0, 1, 0])
    assert (matrix.tp, matrix.fp, matrix.tn, matrix.fn) == (1, 1, 1, 1)
    assert matrix.precision == matrix.recall == matrix.f1 == 0.5
    assert log_loss([0.9, 0.1], [1, 0]) == pytest.approx(-math.log(0.9))
    assert sigmoid(0) == 0.5
    assert sigmoid(800) == 1.0
    assert sigmoid(-800) == 0.0


def test_two_proportion_z_exact() -> None:
    # 50/100 vs 65/100: pooled 0.575, SE sqrt(0.575*0.425*0.02).
    result = two_proportion_z(50, 100, 65, 100)
    assert result.difference == pytest.approx(0.15)
    assert result.z == pytest.approx(0.15 / math.sqrt(0.575 * 0.425 * 0.02))
    assert result.p_value == pytest.approx(0.0319, abs=0.0005)
    assert result.relative_lift_percent == pytest.approx(30.0)
    assert result.ci_low > 0
    with pytest.raises(ValidationError, match="identical"):
        two_proportion_z(0, 100, 0, 100)
    with pytest.raises(ValidationError):
        two_proportion_z(101, 100, 1, 100)


def test_welch_t_exact() -> None:
    # Means 13 vs 18, both sample variances 20/3, SE sqrt(10/3), df 6.
    result = welch_t([10, 12, 14, 16], [15, 17, 19, 21])
    assert result.difference == 5.0
    assert result.t == pytest.approx(5 / math.sqrt(10 / 3))
    assert result.df == pytest.approx(6.0)
    assert result.p_value == pytest.approx(0.0338, abs=0.0005)
    assert result.cohens_d == pytest.approx(5 / math.sqrt(20 / 3))
    with pytest.raises(ValidationError, match="constant"):
        welch_t([1, 1], [2, 2])
    with pytest.raises(ValidationError, match="at least 2"):
        welch_t([1], [2, 3])


def test_sample_size_and_power_are_inverse() -> None:
    # Standard result: 10% baseline, 2pp effect, alpha .05, power .8.
    per_arm = sample_size_proportion(0.10, 0.02)
    assert per_arm == 3841
    assert power_proportion(0.10, 0.02, per_arm) == pytest.approx(0.8, abs=0.01)
    # 2*((1.96+0.8416)*10/5)^2 = 62.8 -> 63 per arm.
    assert sample_size_mean(5, 10) == 63
    assert power_mean(5, 10, 63) == pytest.approx(0.8, abs=0.01)
    assert sample_size_proportion(0.10, 0.04) < per_arm
    with pytest.raises(ValidationError):
        sample_size_proportion(0.10, 0.0)
    with pytest.raises(ValidationError):
        sample_size_mean(5, 0)
