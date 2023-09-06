"""Churn and piece-loss prediction with logistic regression.

Training, persistence and scoring around
:mod:`linenloop.churn_features` (behaviour extraction and labels)
and :mod:`linenloop.logistic` (the from-scratch model). Model runs
and scores persist with coefficients and per-customer explanations,
in the spirit of the credit score: no black box.
"""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from linenloop import validation as v
from linenloop.churn_features import FEATURES, TARGETS, extract_features
from linenloop.customers import get_customer
from linenloop.db import Database, Row, mutation, utc_now
from linenloop.errors import ValidationError
from linenloop.logistic import (
    LogisticModel,
    contribution_breakdown,
    explain_coefficients,
    fit_logistic,
    predict_probability,
)
from linenloop.records import ensure_new_code, fetch_by_code, list_coded

__all__ = [
    "FEATURES",
    "TARGETS",
    "band_for",
    "explain_customer",
    "extract_features",
    "get_model_run",
    "list_model_runs",
    "list_scores",
    "score_customers",
    "train_model",
]

MIN_TRAINING_ROWS = 10
MIN_CLASS_ROWS = 3


def _vector(row: Row) -> list[float]:
    features: dict[str, float] = row["features"]
    return [features[name] for name in FEATURES]


@mutation
def train_model(
    db: Database,
    actor: str,
    code: str,
    target: str = "churn",
    as_of: str | None = None,
    seed: int = 42,
    test_fraction: float = 0.25,
    l2: float = 1.0,
    learning_rate: float = 0.1,
    iterations: int = 2000,
) -> Row:
    code = v.require_code(code, "model run code")
    ensure_new_code(db, "churn_model_runs", code, "model run code")
    target = v.require_choice(target, TARGETS, "target")
    horizon = as_of or date.today().isoformat()
    rows = [row for row in extract_features(db, horizon, target) if row["label"] is not None]
    positives = sum(int(row["label"]) for row in rows)
    negatives = len(rows) - positives
    if len(rows) < MIN_TRAINING_ROWS or positives < MIN_CLASS_ROWS or negatives < MIN_CLASS_ROWS:
        raise ValidationError(
            f"not enough labelled customers to train {target}: {len(rows)} labelled "
            f"({positives} positive, {negatives} negative); need at least "
            f"{MIN_TRAINING_ROWS} rows and {MIN_CLASS_ROWS} per class"
        )
    model, metrics = fit_logistic(
        [_vector(row) for row in rows],
        [int(row["label"]) for row in rows],
        FEATURES,
        seed=seed,
        test_fraction=test_fraction,
        l2=l2,
        learning_rate=learning_rate,
        iterations=iterations,
    )
    explanation = explain_coefficients(model)
    cursor = db.execute(
        "INSERT INTO churn_model_runs (code, target, as_of, seed, train_n, test_n,"
        " positive_n, features, coefficients, scaling, metrics, params, actor,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            target,
            horizon,
            seed,
            metrics["train_n"],
            metrics["test_n"],
            positives,
            json.dumps(list(FEATURES)),
            json.dumps(
                {
                    "intercept": model.intercept,
                    "weights": dict(zip(FEATURES, model.coefficients, strict=True)),
                },
                sort_keys=True,
            ),
            json.dumps(
                {
                    "means": dict(zip(FEATURES, model.means, strict=True)),
                    "stds": dict(zip(FEATURES, model.stds, strict=True)),
                },
                sort_keys=True,
            ),
            json.dumps({**metrics, "explanation": explanation}, sort_keys=True),
            json.dumps(
                {
                    "test_fraction": test_fraction,
                    "l2": l2,
                    "learning_rate": learning_rate,
                    "iterations": iterations,
                    "iterations_run": model.iterations_run,
                    "converged": model.converged,
                    "final_loss": round(model.final_loss, 6),
                },
                sort_keys=True,
            ),
            actor,
            utc_now(),
        ),
    )
    db.audit(
        actor,
        "predict.train",
        "churn_model_run",
        cursor.lastrowid,
        {"code": code, "target": target, "test_auc": metrics["test"]["auc"]},
    )
    return get_model_run(db, code)


def get_model_run(db: Database, code: str) -> Row:
    row = fetch_by_code(
        db,
        "SELECT * FROM churn_model_runs WHERE code = ?",
        code,
        "model run",
        "model run code",
    )
    for field in ("features", "coefficients", "scaling", "metrics", "params"):
        row[field] = json.loads(str(row[field]))
    return row


def list_model_runs(db: Database, limit: int = 500) -> list[Row]:
    rows = list_coded(db, "churn_model_runs", limit)
    for row in rows:
        row["metrics"] = json.loads(str(row["metrics"]))
        for field in ("features", "coefficients", "scaling", "params"):
            row.pop(field, None)
    return rows


def _load_model(run: Row) -> LogisticModel:
    names = tuple(str(name) for name in run["features"])
    weights: dict[str, Any] = run["coefficients"]["weights"]
    means: dict[str, Any] = run["scaling"]["means"]
    stds: dict[str, Any] = run["scaling"]["stds"]
    return LogisticModel(
        feature_names=names,
        means=tuple(float(means[name]) for name in names),
        stds=tuple(float(stds[name]) for name in names),
        intercept=float(run["coefficients"]["intercept"]),
        coefficients=tuple(float(weights[name]) for name in names),
        iterations_run=int(run["params"].get("iterations_run", 0)),
        final_loss=float(run["params"].get("final_loss", 0.0)),
        converged=bool(run["params"].get("converged", False)),
    )


def band_for(probability: float) -> str:
    if probability >= 0.6:
        return "high"
    if probability >= 0.3:
        return "medium"
    return "low"


@mutation
def score_customers(db: Database, actor: str, code: str, as_of: str | None = None) -> list[Row]:
    """Score every customer with a persisted model; replaces prior scores."""
    run = get_model_run(db, code)
    model = _load_model(run)
    horizon = as_of or str(run["as_of"])
    rows = extract_features(db, horizon, str(run["target"]))
    db.execute("DELETE FROM churn_scores WHERE run_id = ?", (run["id"],))
    scored: list[Row] = []
    for row in rows:
        vector = [float(row["features"][name]) for name in model.feature_names]
        probability = predict_probability(model, vector)
        explanation = contribution_breakdown(model, vector)[:3]
        db.execute(
            "INSERT INTO churn_scores (run_id, customer_id, probability, band,"
            " explanation, scored_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run["id"],
                row["customer_id"],
                probability,
                band_for(probability),
                json.dumps({"top_contributions": explanation}, sort_keys=True),
                utc_now(),
            ),
        )
        scored.append(
            {
                "customer_code": row["customer_code"],
                "status": row["status"],
                "probability": round(probability, 4),
                "band": band_for(probability),
                "top_contributions": explanation,
            }
        )
    db.audit(
        actor,
        "predict.score",
        "churn_model_run",
        int(run["id"]),
        {"code": code, "customers": len(scored), "as_of": horizon},
    )
    scored.sort(key=lambda row: float(row["probability"]), reverse=True)
    return scored


def list_scores(db: Database, code: str, band: str | None = None, limit: int = 500) -> list[Row]:
    run = get_model_run(db, code)
    v.require_int(limit, "limit", 1, 10000)
    if band is not None:
        band = v.require_choice(band, ("low", "medium", "high"), "band")
    rows = db.query(
        "SELECT cu.code AS customer_code, s.probability, s.band, s.explanation,"
        " s.scored_at FROM churn_scores s JOIN customers cu ON cu.id = s.customer_id"
        " WHERE s.run_id = ? AND (? IS NULL OR s.band = ?)"
        " ORDER BY s.probability DESC LIMIT ?",
        (run["id"], band, band, limit),
    )
    for row in rows:
        row["probability"] = round(float(row["probability"]), 4)
        row["explanation"] = json.loads(str(row["explanation"]))
    return rows


def explain_customer(db: Database, code: str, customer_code: str) -> Row:
    """Full contribution breakdown for one customer under one model."""
    run = get_model_run(db, code)
    customer = get_customer(db, customer_code)
    model = _load_model(run)
    rows = extract_features(db, str(run["as_of"]), str(run["target"]))
    match = next((row for row in rows if row["customer_id"] == customer["id"]), None)
    if match is None:  # pragma: no cover - customer exists, extraction covers all
        raise ValidationError(f"no features extracted for {customer_code}")
    vector = [float(match["features"][name]) for name in model.feature_names]
    probability = predict_probability(model, vector)
    return {
        "model_code": code,
        "customer_code": customer_code,
        "target": run["target"],
        "probability": round(probability, 4),
        "band": band_for(probability),
        "label": match["label"],
        "contributions": contribution_breakdown(model, vector),
    }
