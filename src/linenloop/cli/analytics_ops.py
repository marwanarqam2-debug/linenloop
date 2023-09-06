"""Predict and experiment command groups (see cli/analytics.py).

Exit-1 negatives: prediction scores containing a high-risk
customer; experiment analyses that are not significant.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from linenloop import churn_model as churn
from linenloop import experiment_reports, experiments
from linenloop.cli import common as c
from linenloop.cli.common import Args, Result
from linenloop.db import Database

if TYPE_CHECKING:
    from linenloop.cli.common import SubParsers

req, int_arg, dft = c.required, c.integer, c.defaulted
LIMIT = c.LIMIT_ARG


def _float_arg(name: str, default: float) -> c.ArgSpec:
    return (name, {"type": float, "default": default})


# --- predict --------------------------------------------------------------


def _predict_train(db: Database, a: Args) -> Result:
    return churn.train_model(
        db,
        c.actor_from(a),
        a.code,
        a.target,
        a.as_of,
        a.seed,
        a.test_fraction,
        a.l2,
        a.learning_rate,
        a.iterations,
    ), 0


def _predict_score(db: Database, a: Args) -> Result:
    rows = churn.score_customers(db, c.actor_from(a), a.code, a.as_of)
    return rows, 1 if any(row["band"] == "high" for row in rows) else 0


def _predict_dataset(db: Database, a: Args) -> Result:
    rows = churn.extract_features(db, a.as_of, a.target)
    labelled = [row for row in rows if row["label"] is not None]
    summary: dict[str, Any] = {
        "target": a.target,
        "as_of": a.as_of,
        "customers": len(rows),
        "labelled": len(labelled),
        "positive": sum(int(row["label"]) for row in labelled),
        "negative": len(labelled) - sum(int(row["label"]) for row in labelled),
        "excluded": len(rows) - len(labelled),
        "features": list(churn.FEATURES),
    }
    return summary, 0


def _register_predict(groups: SubParsers) -> None:
    g = c.add_group(groups, "predict", "churn/loss prediction (logistic regression)")
    c.register_table(
        g,
        {
            "dataset": (
                "labelled dataset summary for a target and as-of date",
                _predict_dataset,
                (req("--as-of"), dft("--target", "churn")),
            ),
            "train": (
                "train and persist a model run",
                _predict_train,
                (
                    req("--code"),
                    dft("--target", "churn"),
                    "--as-of",
                    int_arg("--seed", 42),
                    _float_arg("--test-fraction", 0.25),
                    _float_arg("--l2", 1.0),
                    _float_arg("--learning-rate", 0.1),
                    int_arg("--iterations", 2000),
                ),
            ),
            "show": (
                "show one model run with metrics and coefficients",
                lambda db, a: (churn.get_model_run(db, a.code), 0),
                ("code",),
            ),
            "score": (
                "score all customers (exit 1 when any is high risk)",
                _predict_score,
                ("code", "--as-of"),
            ),
            "scores": (
                "persisted scores, highest risk first",
                lambda db, a: (churn.list_scores(db, a.code, a.band, a.limit), 0),
                ("code", "--band", LIMIT),
            ),
            "explain": (
                "why one customer scores as they do",
                lambda db, a: (churn.explain_customer(db, a.code, a.customer), 0),
                ("code", req("--customer")),
            ),
        },
    )
    c.list_leaf(g, "list model runs", lambda db, a: (churn.list_model_runs(db, a.limit), 0))


# --- experiment -----------------------------------------------------------


def _experiment_create(db: Database, a: Args) -> Result:
    return experiments.create_experiment(
        db,
        c.actor_from(a),
        a.code,
        a.name,
        a.metric_kind,
        a.primary_metric,
        a.hypothesis or "",
        a.allocation_bps,
        a.salt,
    ), 0


def _experiment_assign(db: Database, a: Args) -> Result:
    subjects = [part.strip() for part in a.subjects.split(",") if part.strip()]
    return experiments.assign_subjects(db, c.actor_from(a), a.code, subjects), 0


def _experiment_analyse(db: Database, a: Args) -> Result:
    report = experiment_reports.analyse_experiment(db, a.code, a.alpha)
    return report, 0 if report["significant"] else 1


def _experiment_plan(db: Database, a: Args) -> Result:
    return experiment_reports.plan_sample_size(
        a.metric_kind, a.mde, a.baseline_rate, a.stdev, a.alpha, a.power
    ), 0


def _register_experiment(groups: SubParsers) -> None:
    g = c.add_group(groups, "experiment", "A/B experiments for operational changes")
    c.register_table(
        g,
        {
            "create": (
                "register an experiment (draft)",
                _experiment_create,
                (
                    req("--code"),
                    req("--name"),
                    req("--metric-kind"),
                    req("--primary-metric"),
                    "--hypothesis",
                    int_arg("--allocation-bps", 5000),
                    "--salt",
                ),
            ),
            "show": (
                "show one experiment",
                lambda db, a: (experiments.get_experiment(db, a.code), 0),
                ("code",),
            ),
            "start": (
                "start a draft experiment",
                c.status_handler(experiments.set_experiment_status, "running"),
                ("code",),
            ),
            "stop": (
                "stop a running experiment",
                c.status_handler(experiments.set_experiment_status, "stopped"),
                ("code",),
            ),
            "assign": (
                "assign subjects deterministically (comma-separated)",
                _experiment_assign,
                ("code", req("--subjects")),
            ),
            "assignments": (
                "list assignments",
                lambda db, a: (experiments.list_assignments(db, a.code, a.variant, a.limit), 0),
                ("code", "--variant", LIMIT),
            ),
            "observe": (
                "record an observation for an assigned subject",
                lambda db, a: (
                    experiments.record_observation(
                        db, c.actor_from(a), a.code, a.subject, a.value, a.observed_on
                    ),
                    0,
                ),
                (
                    "code",
                    req("--subject"),
                    ("--value", {"type": float, "required": True}),
                    "--observed-on",
                ),
            ),
            "summary": (
                "per-arm assignment and observation summary",
                lambda db, a: (experiment_reports.observation_summary(db, a.code), 0),
                ("code",),
            ),
            "analyse": (
                "decision report (exit 1 when not significant)",
                _experiment_analyse,
                ("code", _float_arg("--alpha", 0.05)),
            ),
            "plan": (
                "sample size per arm before starting",
                _experiment_plan,
                (
                    req("--metric-kind"),
                    ("--mde", {"type": float, "required": True}),
                    c.floating("--baseline-rate"),
                    c.floating("--stdev"),
                    _float_arg("--alpha", 0.05),
                    _float_arg("--power", 0.8),
                ),
            ),
            "decide": (
                "record the decision with its report",
                lambda db, a: (
                    experiment_reports.decide_experiment(
                        db, c.actor_from(a), a.code, a.decision, a.note or ""
                    ),
                    0,
                ),
                ("code", req("--decision"), "--note"),
            ),
        },
    )
    c.list_leaf(
        g,
        "list experiments",
        lambda db, a: (experiments.list_experiments(db, a.status, a.limit), 0),
        "--status",
    )


def register(groups: SubParsers) -> None:
    _register_predict(groups)
    _register_experiment(groups)
