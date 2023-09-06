"""Hypothesis tests and power/sample-size arithmetic, from scratch.

The experiment framework's verdicts rest on these: a two-proportion
z-test for conversion-style metrics, Welch's t-test (unequal
variances -- operational changes rarely preserve variance) for
continuous ones, and normal-approximation power calculations so an
experiment is sized before it starts rather than rationalised after.
Effect sizes (Cohen's h / d) travel with every p-value: significance
without magnitude is how trivial changes get shipped.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from linenloop.analytics_stats import mean, normal_cdf, normal_ppf, t_cdf, t_ppf, variance
from linenloop.errors import ValidationError


def _check_alpha(alpha: float) -> None:
    if not 0.0 < alpha < 1.0:
        raise ValidationError(f"alpha must be in (0, 1): {alpha}")


@dataclass(frozen=True)
class ProportionTest:
    control_n: int
    control_rate: float
    treatment_n: int
    treatment_rate: float
    difference: float
    relative_lift_percent: float | None
    z: float
    p_value: float
    ci_low: float
    ci_high: float
    cohens_h: float


def two_proportion_z(
    control_successes: int,
    control_n: int,
    treatment_successes: int,
    treatment_n: int,
    alpha: float = 0.05,
) -> ProportionTest:
    """Pooled two-proportion z-test; CI uses the unpooled standard error."""
    _check_alpha(alpha)
    for successes, n, label in (
        (control_successes, control_n, "control"),
        (treatment_successes, treatment_n, "treatment"),
    ):
        if n < 1 or not 0 <= successes <= n:
            raise ValidationError(f"{label} successes must be within 0..n with n >= 1")
    p_control = control_successes / control_n
    p_treatment = treatment_successes / treatment_n
    pooled = (control_successes + treatment_successes) / (control_n + treatment_n)
    if pooled in (0.0, 1.0):
        raise ValidationError("two-proportion test is undefined when every outcome is identical")
    pooled_se = math.sqrt(pooled * (1 - pooled) * (1 / control_n + 1 / treatment_n))
    difference = p_treatment - p_control
    z = difference / pooled_se
    p_value = 2 * (1 - normal_cdf(abs(z)))
    unpooled_se = math.sqrt(
        p_control * (1 - p_control) / control_n + p_treatment * (1 - p_treatment) / treatment_n
    )
    margin = normal_ppf(1 - alpha / 2) * unpooled_se
    return ProportionTest(
        control_n=control_n,
        control_rate=p_control,
        treatment_n=treatment_n,
        treatment_rate=p_treatment,
        difference=difference,
        relative_lift_percent=(100 * difference / p_control if p_control else None),
        z=z,
        p_value=p_value,
        ci_low=difference - margin,
        ci_high=difference + margin,
        cohens_h=2 * (math.asin(math.sqrt(p_treatment)) - math.asin(math.sqrt(p_control))),
    )


@dataclass(frozen=True)
class WelchTest:
    control_n: int
    control_mean: float
    control_stdev: float
    treatment_n: int
    treatment_mean: float
    treatment_stdev: float
    difference: float
    t: float
    df: float
    p_value: float
    ci_low: float
    ci_high: float
    cohens_d: float


def welch_t(control: Sequence[float], treatment: Sequence[float], alpha: float = 0.05) -> WelchTest:
    """Welch's two-sample t-test with Satterthwaite degrees of freedom."""
    _check_alpha(alpha)
    if len(control) < 2 or len(treatment) < 2:
        raise ValidationError("Welch's t-test needs at least 2 observations per arm")
    if not all(math.isfinite(value) for value in (*control, *treatment)):
        raise ValidationError("observations must be finite numbers")
    n_c, n_t = len(control), len(treatment)
    mean_c, mean_t = mean(control), mean(treatment)
    var_c, var_t = variance(control), variance(treatment)
    if var_c == 0 and var_t == 0:
        raise ValidationError("Welch's t-test is undefined when both arms are constant")
    se_squared = var_c / n_c + var_t / n_t
    difference = mean_t - mean_c
    t_stat = difference / math.sqrt(se_squared)
    df = se_squared**2 / ((var_c / n_c) ** 2 / (n_c - 1) + (var_t / n_t) ** 2 / (n_t - 1))
    p_value = 2 * (1 - t_cdf(abs(t_stat), df))
    margin = t_ppf(1 - alpha / 2, df) * math.sqrt(se_squared)
    pooled_sd = math.sqrt(((n_c - 1) * var_c + (n_t - 1) * var_t) / (n_c + n_t - 2))
    return WelchTest(
        control_n=n_c,
        control_mean=mean_c,
        control_stdev=math.sqrt(var_c),
        treatment_n=n_t,
        treatment_mean=mean_t,
        treatment_stdev=math.sqrt(var_t),
        difference=difference,
        t=t_stat,
        df=df,
        p_value=p_value,
        ci_low=difference - margin,
        ci_high=difference + margin,
        cohens_d=difference / pooled_sd if pooled_sd else 0.0,
    )


def _check_power_inputs(alpha: float, power: float) -> None:
    _check_alpha(alpha)
    if not 0.0 < power < 1.0:
        raise ValidationError(f"power must be in (0, 1): {power}")


def sample_size_proportion(
    baseline_rate: float,
    minimum_detectable_effect: float,
    alpha: float = 0.05,
    power: float = 0.8,
) -> int:
    """Per-arm n to detect an absolute rate shift (normal approximation)."""
    _check_power_inputs(alpha, power)
    if not 0.0 < baseline_rate < 1.0:
        raise ValidationError(f"baseline rate must be in (0, 1): {baseline_rate}")
    treated = baseline_rate + minimum_detectable_effect
    if minimum_detectable_effect == 0 or not 0.0 < treated < 1.0:
        raise ValidationError(
            "minimum detectable effect must move the rate within (0, 1) and be non-zero"
        )
    z_alpha = normal_ppf(1 - alpha / 2)
    z_power = normal_ppf(power)
    pooled = (baseline_rate + treated) / 2
    numerator = (
        z_alpha * math.sqrt(2 * pooled * (1 - pooled))
        + z_power * math.sqrt(baseline_rate * (1 - baseline_rate) + treated * (1 - treated))
    ) ** 2
    return math.ceil(numerator / minimum_detectable_effect**2)


def power_proportion(
    baseline_rate: float,
    minimum_detectable_effect: float,
    per_arm_n: int,
    alpha: float = 0.05,
) -> float:
    """Achieved power of a proportion test at a given per-arm n."""
    _check_alpha(alpha)
    if per_arm_n < 1:
        raise ValidationError(f"per-arm n must be at least 1: {per_arm_n}")
    treated = baseline_rate + minimum_detectable_effect
    if not 0.0 < baseline_rate < 1.0 or not 0.0 < treated < 1.0:
        raise ValidationError("rates must be in (0, 1)")
    if minimum_detectable_effect == 0:
        raise ValidationError("minimum detectable effect must be non-zero")
    pooled = (baseline_rate + treated) / 2
    z_alpha = normal_ppf(1 - alpha / 2)
    z_power = (
        math.sqrt(per_arm_n) * abs(minimum_detectable_effect)
        - z_alpha * math.sqrt(2 * pooled * (1 - pooled))
    ) / math.sqrt(baseline_rate * (1 - baseline_rate) + treated * (1 - treated))
    return normal_cdf(z_power)


def sample_size_mean(
    minimum_detectable_effect: float,
    stdev: float,
    alpha: float = 0.05,
    power: float = 0.8,
) -> int:
    """Per-arm n to detect a mean shift, given a common standard deviation."""
    _check_power_inputs(alpha, power)
    if stdev <= 0 or minimum_detectable_effect == 0:
        raise ValidationError("stdev must be positive and the effect non-zero")
    z = normal_ppf(1 - alpha / 2) + normal_ppf(power)
    return math.ceil(2 * (z * stdev / abs(minimum_detectable_effect)) ** 2)


def power_mean(
    minimum_detectable_effect: float,
    stdev: float,
    per_arm_n: int,
    alpha: float = 0.05,
) -> float:
    _check_alpha(alpha)
    if stdev <= 0 or minimum_detectable_effect == 0 or per_arm_n < 1:
        raise ValidationError("stdev/effect must be non-zero and per-arm n at least 1")
    z_power = abs(minimum_detectable_effect) / (stdev * math.sqrt(2 / per_arm_n)) - normal_ppf(
        1 - alpha / 2
    )
    return normal_cdf(z_power)
