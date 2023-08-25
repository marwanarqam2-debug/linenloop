"""Classification metrics: AUC, confusion, log-loss.

Split from analytics_stats so each module stays reviewable; the
rank-based AUC handles ties by average rank, so a constant score
earns exactly 0.5.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from linenloop.analytics_stats import check_values
from linenloop.errors import ValidationError


def sigmoid(z: float) -> float:
    """Numerically stable logistic function."""
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    exp_z = math.exp(z)
    return exp_z / (1 + exp_z)


def auc(scores: Sequence[float], labels: Sequence[int]) -> float:
    """Area under the ROC curve by the rank (Mann-Whitney) method.

    Tied scores share their average rank, so a constant score earns
    exactly 0.5 rather than whatever the sort order felt like.
    """
    cleaned = check_values(scores, "scores", 2)
    if len(cleaned) != len(labels) or any(label not in (0, 1) for label in labels):
        raise ValidationError("labels must be 0/1 and match the scores in length")
    positives = sum(labels)
    negatives = len(labels) - positives
    if positives == 0 or negatives == 0:
        raise ValidationError("AUC is undefined when only one class is present")
    order = sorted(range(len(cleaned)), key=lambda i: cleaned[i])
    ranks = [0.0] * len(cleaned)
    index = 0
    while index < len(order):
        end = index
        while end + 1 < len(order) and cleaned[order[end + 1]] == cleaned[order[index]]:
            end += 1
        average_rank = (index + end) / 2 + 1
        for position in range(index, end + 1):
            ranks[order[position]] = average_rank
        index = end + 1
    rank_sum = sum(rank for rank, label in zip(ranks, labels, strict=True) if label == 1)
    return (rank_sum - positives * (positives + 1) / 2) / (positives * negatives)


@dataclass(frozen=True)
class Confusion:
    tp: int
    fp: int
    tn: int
    fn: int
    precision: float | None
    recall: float | None
    specificity: float | None
    f1: float | None
    accuracy: float


def confusion(scores: Sequence[float], labels: Sequence[int], threshold: float = 0.5) -> Confusion:
    cleaned = check_values(scores, "scores")
    if len(cleaned) != len(labels) or any(label not in (0, 1) for label in labels):
        raise ValidationError("labels must be 0/1 and match the scores in length")
    tp = fp = tn = fn = 0
    for score, label in zip(cleaned, labels, strict=True):
        predicted = score >= threshold
        if predicted and label == 1:
            tp += 1
        elif predicted:
            fp += 1
        elif label == 1:
            fn += 1
        else:
            tn += 1
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    specificity = tn / (tn + fp) if tn + fp else None
    f1 = (
        2 * precision * recall / (precision + recall)
        if precision and recall
        else (0.0 if precision == 0.0 or recall == 0.0 else None)
    )
    return Confusion(tp, fp, tn, fn, precision, recall, specificity, f1, (tp + tn) / len(cleaned))


def log_loss(scores: Sequence[float], labels: Sequence[int]) -> float:
    cleaned = check_values(scores, "scores")
    if len(cleaned) != len(labels) or any(label not in (0, 1) for label in labels):
        raise ValidationError("labels must be 0/1 and match the scores in length")
    total = 0.0
    for score, label in zip(cleaned, labels, strict=True):
        clipped = min(max(score, 1e-15), 1 - 1e-15)
        total += label * math.log(clipped) + (1 - label) * math.log(1 - clipped)
    return -total / len(cleaned)
