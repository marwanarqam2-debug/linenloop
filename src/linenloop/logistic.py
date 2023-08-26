"""Logistic regression from scratch: standardise, descend, evaluate.

Full-batch gradient descent on the L2-penalised log-loss, features
standardised on the training split only (scaling on all data leaks
the test set into training). The split is stratified and seeded, so
a run is reproducible to the digit. Coefficients are per standard
deviation, which is what makes them comparable as explanations.
No matrix library, no solver black box: every step is visible and
the synthetic-data tests recover known coefficients through it.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

from linenloop.analytics_metrics import auc, confusion, log_loss, sigmoid
from linenloop.analytics_stats import mean, stdev
from linenloop.db import Row
from linenloop.errors import ValidationError


@dataclass(frozen=True)
class LogisticModel:
    feature_names: tuple[str, ...]
    means: tuple[float, ...]
    stds: tuple[float, ...]
    intercept: float
    coefficients: tuple[float, ...]
    iterations_run: int
    final_loss: float
    converged: bool


def _validate(
    features: Sequence[Sequence[float]], labels: Sequence[int], names: Sequence[str]
) -> None:
    if len(features) != len(labels) or len(features) < 6:
        raise ValidationError(
            f"logistic regression needs at least 6 labelled rows: {len(features)}"
        )
    if any(label not in (0, 1) for label in labels):
        raise ValidationError("labels must be 0/1")
    if sum(labels) < 2 or sum(labels) > len(labels) - 2:
        raise ValidationError("both classes need at least 2 examples to split and train")
    width = len(names)
    if width == 0 or any(len(row) != width for row in features):
        raise ValidationError("every feature row must match the feature names in width")
    if not all(math.isfinite(value) for row in features for value in row):
        raise ValidationError("features must be finite numbers")


def stratified_split(
    labels: Sequence[int], test_fraction: float, seed: int
) -> tuple[list[int], list[int]]:
    """Seeded stratified split; each class keeps its share in test."""
    if not 0.0 < test_fraction < 1.0:
        raise ValidationError(f"test fraction must be in (0, 1): {test_fraction}")
    rng = random.Random(seed)  # noqa: S311 - reproducibility, not cryptography
    train: list[int] = []
    test: list[int] = []
    for label in (0, 1):
        indices = [i for i, value in enumerate(labels) if value == label]
        rng.shuffle(indices)
        test_n = max(1, round(len(indices) * test_fraction))
        test_n = min(test_n, len(indices) - 1)
        test.extend(indices[:test_n])
        train.extend(indices[test_n:])
    return sorted(train), sorted(test)


def _standardise(
    rows: Sequence[Sequence[float]], means: Sequence[float], stds: Sequence[float]
) -> list[list[float]]:
    return [[(value - means[j]) / stds[j] for j, value in enumerate(row)] for row in rows]


def fit_logistic(
    features: Sequence[Sequence[float]],
    labels: Sequence[int],
    feature_names: Sequence[str],
    *,
    seed: int = 42,
    test_fraction: float = 0.25,
    l2: float = 1.0,
    learning_rate: float = 0.1,
    iterations: int = 2000,
) -> tuple[LogisticModel, Row]:
    """Train and evaluate; returns the model and split metrics.

    ``l2`` is the penalty strength on the mean log-loss (intercept
    unpenalised). Descent stops early when the loss improvement
    falls below 1e-10, and says whether it converged.
    """
    _validate(features, labels, feature_names)
    if l2 < 0 or learning_rate <= 0 or iterations < 1:
        raise ValidationError("l2 must be >= 0, learning rate and iterations positive")
    train_idx, test_idx = stratified_split(labels, test_fraction, seed)
    train_rows = [features[i] for i in train_idx]
    train_labels = [labels[i] for i in train_idx]
    width = len(feature_names)
    means = tuple(mean([row[j] for row in train_rows]) for j in range(width))
    # A constant feature gets std 1: its standardised column is all
    # zeros, its coefficient stays at zero, and nothing divides by 0.
    stds = tuple(stdev([row[j] for row in train_rows]) or 1.0 for j in range(width))
    scaled = _standardise(train_rows, means, stds)
    weights = [0.0] * width
    intercept = 0.0
    previous_loss = math.inf
    loss = math.inf
    converged = False
    run = 0
    n = len(scaled)
    while run < iterations:
        run += 1
        grad_w = [0.0] * width
        grad_b = 0.0
        loss = 0.0
        for row, label in zip(scaled, train_labels, strict=True):
            z = intercept + sum(w * x for w, x in zip(weights, row, strict=True))
            predicted = sigmoid(z)
            error = predicted - label
            grad_b += error
            for j, x in enumerate(row):
                grad_w[j] += error * x
            clipped = min(max(predicted, 1e-15), 1 - 1e-15)
            loss -= label * math.log(clipped) + (1 - label) * math.log(1 - clipped)
        loss = loss / n + l2 * sum(w * w for w in weights) / (2 * n)
        for j in range(width):
            weights[j] -= learning_rate * (grad_w[j] / n + l2 * weights[j] / n)
        intercept -= learning_rate * grad_b / n
        if abs(previous_loss - loss) < 1e-10:
            converged = True
            break
        previous_loss = loss
    model = LogisticModel(
        tuple(feature_names),
        means,
        stds,
        intercept,
        tuple(weights),
        run,
        loss,
        converged,
    )
    metrics: Row = {
        "train_n": len(train_idx),
        "test_n": len(test_idx),
        "train_positive": sum(train_labels),
        "test_positive": sum(labels[i] for i in test_idx),
        "train": _evaluate(model, [features[i] for i in train_idx], train_labels),
        "test": _evaluate(model, [features[i] for i in test_idx], [labels[i] for i in test_idx]),
    }
    return model, metrics


def predict_probability(model: LogisticModel, row: Sequence[float]) -> float:
    if len(row) != len(model.feature_names):
        raise ValidationError("feature row does not match the model width")
    z = model.intercept + sum(
        weight * (value - mean_) / std
        for weight, value, mean_, std in zip(
            model.coefficients, row, model.means, model.stds, strict=True
        )
    )
    return sigmoid(z)


def _evaluate(model: LogisticModel, rows: Sequence[Sequence[float]], labels: Sequence[int]) -> Row:
    scores = [predict_probability(model, row) for row in rows]
    matrix = confusion(scores, labels)
    return {
        "auc": round(auc(scores, labels), 4) if 0 < sum(labels) < len(labels) else None,
        "accuracy": round(matrix.accuracy, 4),
        "precision": round(matrix.precision, 4) if matrix.precision is not None else None,
        "recall": round(matrix.recall, 4) if matrix.recall is not None else None,
        "specificity": (round(matrix.specificity, 4) if matrix.specificity is not None else None),
        "f1": round(matrix.f1, 4) if matrix.f1 is not None else None,
        "log_loss": round(log_loss(scores, labels), 4),
        "tp": matrix.tp,
        "fp": matrix.fp,
        "tn": matrix.tn,
        "fn": matrix.fn,
    }


def explain_coefficients(model: LogisticModel) -> list[Row]:
    """Per-feature effect: odds ratio for a one-standard-deviation rise."""
    rows: list[Row] = []
    for name, weight, mean_, std in zip(
        model.feature_names, model.coefficients, model.means, model.stds, strict=True
    ):
        rows.append(
            {
                "feature": name,
                "coefficient": round(weight, 4),
                "odds_ratio_per_sd": round(math.exp(weight), 4),
                "direction": "increases" if weight > 0 else "decreases" if weight < 0 else "none",
                "train_mean": round(mean_, 4),
                "train_std": round(std, 4),
            }
        )
    rows.sort(key=lambda row: abs(float(row["coefficient"])), reverse=True)
    return rows


def contribution_breakdown(model: LogisticModel, row: Sequence[float]) -> list[Row]:
    """Why this row scores as it does: coefficient x standardised value."""
    if len(row) != len(model.feature_names):
        raise ValidationError("feature row does not match the model width")
    parts: list[Row] = []
    for name, weight, value, mean_, std in zip(
        model.feature_names,
        model.coefficients,
        row,
        model.means,
        model.stds,
        strict=True,
    ):
        standardised = (value - mean_) / std
        parts.append(
            {
                "feature": name,
                "value": round(value, 4),
                "standardised": round(standardised, 4),
                "contribution": round(weight * standardised, 4),
            }
        )
    parts.sort(key=lambda part: abs(float(part["contribution"])), reverse=True)
    return parts
