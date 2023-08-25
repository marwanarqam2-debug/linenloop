"""Statistics from scratch: robust summaries, distributions, tests.

Round Z needs real inference -- elasticity standard errors, A/B test
p-values, power calculations, AUC -- and the project takes no
third-party dependencies, so the maths lives here, written out and
unit-tested against hand-computed values. Nothing is approximated
silently: the normal and t quantiles are bisections on exact CDFs
(the t CDF via the regularised incomplete beta function, continued
fraction), and degenerate input (empty series, zero variance, a
single class) raises :class:`ValidationError` instead of returning
a plausible-looking number.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from linenloop.errors import ValidationError


def check_values(values: Sequence[float], field: str, minimum: int = 1) -> list[float]:
    cleaned = [float(value) for value in values]
    if len(cleaned) < minimum:
        raise ValidationError(f"{field} needs at least {minimum} point(s): {len(cleaned)}")
    if not all(math.isfinite(value) for value in cleaned):
        raise ValidationError(f"{field} must contain only finite numbers")
    return cleaned


def mean(values: Sequence[float]) -> float:
    cleaned = check_values(values, "values")
    return sum(cleaned) / len(cleaned)


def variance(values: Sequence[float], *, sample: bool = True) -> float:
    """Variance; sample (n-1) by default, population on request."""
    cleaned = check_values(values, "values", 2 if sample else 1)
    centre = sum(cleaned) / len(cleaned)
    total = sum((value - centre) ** 2 for value in cleaned)
    return total / (len(cleaned) - 1 if sample else len(cleaned))


def stdev(values: Sequence[float], *, sample: bool = True) -> float:
    return math.sqrt(variance(values, sample=sample))


def quantile(values: Sequence[float], q: float) -> float:
    """Linear-interpolation quantile (the common type-7 definition)."""
    cleaned = sorted(check_values(values, "values"))
    if not 0.0 <= q <= 1.0:
        raise ValidationError(f"quantile must be between 0 and 1: {q}")
    if len(cleaned) == 1:
        return cleaned[0]
    position = q * (len(cleaned) - 1)
    lower = math.floor(position)
    upper = min(lower + 1, len(cleaned) - 1)
    fraction = position - lower
    return cleaned[lower] * (1 - fraction) + cleaned[upper] * fraction


def median(values: Sequence[float]) -> float:
    return quantile(values, 0.5)


def mad(values: Sequence[float]) -> float:
    """Median absolute deviation from the median (unscaled)."""
    cleaned = check_values(values, "values")
    centre = median(cleaned)
    return median([abs(value - centre) for value in cleaned])


def modified_zscores(values: Sequence[float]) -> list[float]:
    """Iglewicz-Hoaglin modified z-scores: 0.6745*(x-median)/MAD.

    A zero MAD means at least half the points sit on the median; the
    score is then undefined, and saying so beats dividing by a fudge.
    """
    cleaned = check_values(values, "values", 3)
    centre = median(cleaned)
    spread = mad(cleaned)
    if spread == 0:
        raise ValidationError("modified z-score is undefined when the MAD is zero")
    return [0.6745 * (value - centre) / spread for value in cleaned]


@dataclass(frozen=True)
class Fences:
    q1: float
    median: float
    q3: float
    iqr: float
    lower: float
    upper: float


def iqr_fences(values: Sequence[float], k: float = 1.5) -> Fences:
    cleaned = check_values(values, "values", 4)
    if k <= 0:
        raise ValidationError(f"fence multiplier must be positive: {k}")
    q1, centre, q3 = quantile(cleaned, 0.25), median(cleaned), quantile(cleaned, 0.75)
    spread = q3 - q1
    return Fences(q1, centre, q3, spread, q1 - k * spread, q3 + k * spread)


def ewma_series(values: Sequence[float], lam: float = 0.3) -> list[float]:
    """Exponentially weighted moving average, seeded at the first point."""
    cleaned = check_values(values, "values")
    if not 0.0 < lam <= 1.0:
        raise ValidationError(f"EWMA lambda must be in (0, 1]: {lam}")
    out: list[float] = []
    current = cleaned[0]
    for value in cleaned:
        current = lam * value + (1 - lam) * current
        out.append(current)
    return out


def ewma_limits(
    centre: float, sigma: float, lam: float, width: float, count: int
) -> list[tuple[float, float]]:
    """Time-varying EWMA control limits around ``centre``.

    The EWMA variance at step i is sigma^2 * lam/(2-lam) *
    (1 - (1-lam)^(2i)); limits start narrow and widen to the
    steady-state width, which is what makes early points judgeable.
    """
    if sigma < 0 or width <= 0 or count < 1 or not 0.0 < lam <= 1.0:
        raise ValidationError("EWMA limits need sigma >= 0, width > 0, lambda in (0, 1]")
    limits: list[tuple[float, float]] = []
    for step in range(1, count + 1):
        factor = math.sqrt(lam / (2 - lam) * (1 - (1 - lam) ** (2 * step)))
        margin = width * sigma * factor
        limits.append((centre - margin, centre + margin))
    return limits


def normal_cdf(z: float) -> float:
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def normal_ppf(p: float) -> float:
    """Inverse normal CDF by bisection on the exact CDF."""
    if not 0.0 < p < 1.0:
        raise ValidationError(f"probability must be in (0, 1): {p}")
    low, high = -12.0, 12.0
    for _ in range(200):
        mid = (low + high) / 2
        if normal_cdf(mid) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def _beta_continued_fraction(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz)."""
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1, a - 1
    c = 1.0
    d = 1 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1 / d
    result = d
    for m in range(1, 501):
        m2 = 2 * m
        for numerator in (
            m * (b - m) * x / ((qam + m2) * (a + m2)),
            -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2)),
        ):
            d = 1 + numerator * d
            if abs(d) < tiny:
                d = tiny
            c = 1 + numerator / c
            if abs(c) < tiny:
                c = tiny
            d = 1 / d
            delta = d * c
            result *= delta
        if abs(delta - 1) < 3e-14:
            break
    return result


def regularised_beta(x: float, a: float, b: float) -> float:
    """Regularised incomplete beta I_x(a, b)."""
    if not 0.0 <= x <= 1.0 or a <= 0 or b <= 0:
        raise ValidationError(f"beta arguments out of range: x={x}, a={a}, b={b}")
    if x in (0.0, 1.0):
        return x
    log_front = (
        math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x)
    )
    front = math.exp(log_front)
    if x < (a + 1) / (a + b + 2):
        return front * _beta_continued_fraction(a, b, x) / a
    return 1 - front * _beta_continued_fraction(b, a, 1 - x) / b


def t_cdf(t: float, df: float) -> float:
    if df <= 0:
        raise ValidationError(f"degrees of freedom must be positive: {df}")
    x = df / (df + t * t)
    tail = 0.5 * regularised_beta(x, df / 2, 0.5)
    return 1 - tail if t >= 0 else tail


def t_ppf(p: float, df: float) -> float:
    if not 0.0 < p < 1.0 or df <= 0:
        raise ValidationError(f"t quantile arguments out of range: p={p}, df={df}")
    low, high = -1e6, 1e6
    for _ in range(200):
        mid = (low + high) / 2
        if t_cdf(mid, df) < p:
            low = mid
        else:
            high = mid
    return (low + high) / 2


def pearson(xs: Sequence[float], ys: Sequence[float]) -> float:
    x_clean, y_clean = check_values(xs, "x values", 2), check_values(ys, "y values", 2)
    if len(x_clean) != len(y_clean):
        raise ValidationError("x and y must have the same length")
    x_mean, y_mean = mean(x_clean), mean(y_clean)
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_clean, y_clean, strict=True))
    sxx = sum((x - x_mean) ** 2 for x in x_clean)
    syy = sum((y - y_mean) ** 2 for y in y_clean)
    if sxx == 0 or syy == 0:
        raise ValidationError("correlation is undefined for a constant series")
    return sxy / math.sqrt(sxx * syy)


@dataclass(frozen=True)
class OlsFit:
    n: int
    slope: float
    intercept: float
    r_squared: float
    residual_se: float
    slope_se: float
    slope_t: float
    slope_p: float
    slope_ci_low: float
    slope_ci_high: float


def ols(xs: Sequence[float], ys: Sequence[float], confidence: float = 0.95) -> OlsFit:
    """Simple OLS with slope inference; degenerate fits fail loudly."""
    x_clean, y_clean = check_values(xs, "x values", 3), check_values(ys, "y values", 3)
    if len(x_clean) != len(y_clean):
        raise ValidationError("x and y must have the same length")
    if not 0.0 < confidence < 1.0:
        raise ValidationError(f"confidence must be in (0, 1): {confidence}")
    n = len(x_clean)
    x_mean, y_mean = mean(x_clean), mean(y_clean)
    sxx = sum((x - x_mean) ** 2 for x in x_clean)
    if sxx == 0:
        raise ValidationError("regression is undefined when x never varies")
    sxy = sum((x - x_mean) * (y - y_mean) for x, y in zip(x_clean, y_clean, strict=True))
    slope = sxy / sxx
    intercept = y_mean - slope * x_mean
    residuals = [y - (intercept + slope * x) for x, y in zip(x_clean, y_clean, strict=True)]
    sse = sum(r * r for r in residuals)
    sst = sum((y - y_mean) ** 2 for y in y_clean)
    if sst == 0:
        raise ValidationError("regression is undefined when y never varies")
    residual_se = math.sqrt(sse / (n - 2))
    slope_se = residual_se / math.sqrt(sxx)
    if slope_se == 0:
        # A perfect fit: the slope is exact, its t statistic infinite.
        slope_t, slope_p = math.copysign(math.inf, slope), 0.0
        ci_low = ci_high = slope
    else:
        slope_t = slope / slope_se
        slope_p = 2 * (1 - t_cdf(abs(slope_t), n - 2))
        margin = t_ppf((1 + confidence) / 2, n - 2) * slope_se
        ci_low, ci_high = slope - margin, slope + margin
    return OlsFit(
        n,
        slope,
        intercept,
        1 - sse / sst,
        residual_se,
        slope_se,
        slope_t,
        slope_p,
        ci_low,
        ci_high,
    )
