"""Experiment decision reports: analysis, power planning, summaries.

Split from :mod:`linenloop.experiments` (registry, assignment,
observations, lifecycle) so each module stays reviewable. The
report carries effect size, confidence interval, p-value and
achieved power together; "not significant" is a negative answer
(CLI exit 1), not a licence to keep peeking until it flips.
"""

from __future__ import annotations

import math
from typing import Any

from linenloop import validation as v
from linenloop.analytics_inference import (
    power_mean,
    power_proportion,
    sample_size_mean,
    sample_size_proportion,
    two_proportion_z,
    welch_t,
)
from linenloop.analytics_stats import mean, stdev
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.experiments import (
    _TRANSITIONS,
    DECISIONS,
    METRIC_KINDS,
    VARIANTS,
    get_experiment,
)
from linenloop.records import check_transition, record_status_change


@mutation
def decide_experiment(db: Database, actor: str, code: str, decision: str, note: str = "") -> Row:
    decision = v.require_choice(decision, DECISIONS, "decision")
    experiment = get_experiment(db, code)
    check_transition(str(experiment["status"]), "decided", _TRANSITIONS, "experiment", code)
    report = analyse_experiment(db, code)
    db.execute(
        "UPDATE experiments SET decision = ?, decision_note = ?, ended_at = ? WHERE id = ?",
        (decision, v.optional_text(note, "decision note", 1000), utc_now(), experiment["id"]),
    )
    record_status_change(
        db,
        actor,
        "experiments",
        "experiment",
        code,
        experiment,
        "decided",
        detail={
            "code": code,
            "decision": decision,
            "significant": report["significant"],
            "p_value": report["p_value"],
        },
    )
    return {**get_experiment(db, code), "report": report}


def _arm_values(db: Database, experiment_id: int) -> dict[str, list[float]]:
    rows = db.query(
        "SELECT variant, value FROM experiment_observations WHERE experiment_id = ? ORDER BY id",
        (experiment_id,),
    )
    arms: dict[str, list[float]] = {"control": [], "treatment": []}
    for row in rows:
        arms[str(row["variant"])].append(float(row["value"]))
    return arms


def analyse_experiment(db: Database, code: str, alpha: float = 0.05) -> Row:
    """Decision report: effect, interval, p-value, power, verdict."""
    experiment = get_experiment(db, code)
    arms = _arm_values(db, int(experiment["id"]))
    control, treatment = arms["control"], arms["treatment"]
    if len(control) < 2 or len(treatment) < 2:
        raise ValidationError(
            f"experiment {code} needs at least 2 observations per arm to analyse: "
            f"control {len(control)}, treatment {len(treatment)}"
        )
    base: dict[str, Any] = {
        "experiment_code": code,
        "metric_kind": experiment["metric_kind"],
        "primary_metric": experiment["primary_metric"],
        "status": experiment["status"],
        "alpha": alpha,
    }
    if experiment["metric_kind"] == "proportion":
        result = two_proportion_z(
            int(sum(control)), len(control), int(sum(treatment)), len(treatment), alpha
        )
        achieved = (
            power_proportion(
                result.control_rate, result.difference, min(len(control), len(treatment)), alpha
            )
            if result.difference and 0 < result.treatment_rate < 1
            else None
        )
        return {
            **base,
            "control": {"n": result.control_n, "rate": round(result.control_rate, 4)},
            "treatment": {"n": result.treatment_n, "rate": round(result.treatment_rate, 4)},
            "difference": round(result.difference, 4),
            "relative_lift_percent": (
                round(result.relative_lift_percent, 2)
                if result.relative_lift_percent is not None
                else None
            ),
            "ci_low": round(result.ci_low, 4),
            "ci_high": round(result.ci_high, 4),
            "statistic": round(result.z, 4),
            "p_value": round(result.p_value, 6),
            "effect_size": round(result.cohens_h, 4),
            "effect_size_kind": "cohens_h",
            "achieved_power_at_observed_effect": (
                round(achieved, 4) if achieved is not None else None
            ),
            **_verdict(result.p_value, result.difference, alpha),
        }
    welch = welch_t(control, treatment, alpha)
    pooled_sd = math.sqrt(
        ((len(control) - 1) * stdev(control) ** 2 + (len(treatment) - 1) * stdev(treatment) ** 2)
        / (len(control) + len(treatment) - 2)
    )
    achieved = (
        power_mean(welch.difference, pooled_sd, min(len(control), len(treatment)), alpha)
        if welch.difference and pooled_sd
        else None
    )
    return {
        **base,
        "control": {
            "n": welch.control_n,
            "mean": round(welch.control_mean, 4),
            "stdev": round(welch.control_stdev, 4),
        },
        "treatment": {
            "n": welch.treatment_n,
            "mean": round(welch.treatment_mean, 4),
            "stdev": round(welch.treatment_stdev, 4),
        },
        "difference": round(welch.difference, 4),
        "relative_lift_percent": (
            round(100 * welch.difference / welch.control_mean, 2) if welch.control_mean else None
        ),
        "ci_low": round(welch.ci_low, 4),
        "ci_high": round(welch.ci_high, 4),
        "statistic": round(welch.t, 4),
        "df": round(welch.df, 2),
        "p_value": round(welch.p_value, 6),
        "effect_size": round(welch.cohens_d, 4),
        "effect_size_kind": "cohens_d",
        "achieved_power_at_observed_effect": (round(achieved, 4) if achieved is not None else None),
        **_verdict(welch.p_value, welch.difference, alpha),
    }


def _verdict(p_value: float, difference: float, alpha: float) -> Row:
    significant = p_value < alpha
    if significant and difference > 0:
        recommendation = "treatment is significantly better; adopting is supported"
    elif significant:
        recommendation = "treatment is significantly worse; reject it"
    else:
        recommendation = (
            "not significant at the chosen alpha; the data do not distinguish "
            "the arms -- extend only with a pre-committed larger sample"
        )
    return {"significant": significant, "recommendation": recommendation}


def plan_sample_size(
    metric_kind: str,
    minimum_detectable_effect: float,
    baseline_rate: float | None = None,
    stdev_value: float | None = None,
    alpha: float = 0.05,
    power: float = 0.8,
) -> Row:
    """Per-arm sample size before an experiment starts."""
    metric_kind = v.require_choice(metric_kind, METRIC_KINDS, "metric kind")
    if metric_kind == "proportion":
        if baseline_rate is None:
            raise ValidationError("proportion planning needs a baseline rate")
        per_arm = sample_size_proportion(baseline_rate, minimum_detectable_effect, alpha, power)
    else:
        if stdev_value is None:
            raise ValidationError("continuous planning needs a standard deviation")
        per_arm = sample_size_mean(minimum_detectable_effect, stdev_value, alpha, power)
    return {
        "metric_kind": metric_kind,
        "minimum_detectable_effect": minimum_detectable_effect,
        "baseline_rate": baseline_rate,
        "stdev": stdev_value,
        "alpha": alpha,
        "power": power,
        "per_arm_n": per_arm,
        "total_n": per_arm * 2,
    }


def observation_summary(db: Database, code: str) -> list[Row]:
    experiment = get_experiment(db, code)
    arms = _arm_values(db, int(experiment["id"]))
    assigned = {
        str(row["variant"]): int(row["n"])
        for row in db.query(
            "SELECT variant, COUNT(*) AS n FROM experiment_assignments"
            " WHERE experiment_id = ? GROUP BY variant",
            (experiment["id"],),
        )
    }
    summary: list[Row] = []
    for variant in VARIANTS:
        values = arms[variant]
        summary.append(
            {
                "variant": variant,
                "assigned": assigned.get(variant, 0),
                "observations": len(values),
                "mean": round(mean(values), 4) if values else None,
                "stdev": round(stdev(values), 4) if len(values) > 1 else None,
            }
        )
    return summary
