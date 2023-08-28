"""Logistic regression recovery and the churn/loss domain around it."""

from __future__ import annotations

import math
import random

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop.churn_model import (
    explain_customer,
    extract_features,
    get_model_run,
    list_model_runs,
    list_scores,
    score_customers,
    train_model,
)
from linenloop.contracts import add_contract, set_contract_line, set_contract_status
from linenloop.db import Database
from linenloop.errors import ValidationError
from linenloop.logistic import (
    explain_coefficients,
    fit_logistic,
    predict_probability,
    stratified_split,
)


def _synthetic(n: int = 600, seed: int = 11) -> tuple[list[list[float]], list[int]]:
    """Labels from logit = -0.5 + 1.2*x1 - 0.8*x2 + 0*x3, x ~ N(0,1)."""
    rng = random.Random(seed)
    features: list[list[float]] = []
    labels: list[int] = []
    for _ in range(n):
        row = [rng.gauss(0, 1), rng.gauss(0, 1), rng.gauss(0, 1)]
        logit = -0.5 + 1.2 * row[0] - 0.8 * row[1]
        probability = 1 / (1 + math.exp(-logit))
        features.append(row)
        labels.append(1 if rng.random() < probability else 0)
    return features, labels


def test_recovers_known_coefficients() -> None:
    features, labels = _synthetic()
    model, metrics = fit_logistic(features, labels, ("x1", "x2", "x3"), l2=0.5)
    assert model.coefficients[0] == pytest.approx(1.2, abs=0.35)
    assert model.coefficients[1] == pytest.approx(-0.8, abs=0.35)
    assert model.coefficients[2] == pytest.approx(0.0, abs=0.3)
    assert model.intercept == pytest.approx(-0.5, abs=0.35)
    assert metrics["test"]["auc"] > 0.72
    assert metrics["train_n"] + metrics["test_n"] == 600
    explanation = explain_coefficients(model)
    assert explanation[0]["feature"] == "x1"
    assert explanation[0]["odds_ratio_per_sd"] > 2.0
    assert predict_probability(model, [3, -3, 0]) > 0.9
    assert predict_probability(model, [-3, 3, 0]) < 0.1


def test_stratified_split_is_seeded_and_balanced() -> None:
    labels = [0] * 80 + [1] * 20
    train_a, test_a = stratified_split(labels, 0.25, seed=42)
    train_b, test_b = stratified_split(labels, 0.25, seed=42)
    assert (train_a, test_a) == (train_b, test_b)
    assert sum(labels[i] for i in test_a) == 5
    assert len(test_a) == 25
    assert sorted(train_a + test_a) == list(range(100))


def test_logistic_degenerate_inputs() -> None:
    with pytest.raises(ValidationError, match="both classes"):
        fit_logistic([[1.0], [2.0]] * 4, [1] * 8, ("x",))
    with pytest.raises(ValidationError, match="at least 6"):
        fit_logistic([[1.0], [2.0]], [0, 1], ("x",))
    # A constant feature is tolerated: coefficient stays at zero.
    features, labels = _synthetic(200)
    padded = [[row[0], 7.0] for row in features]
    model, _ = fit_logistic(padded, labels, ("x1", "constant"))
    assert model.coefficients[1] == pytest.approx(0.0, abs=1e-9)


def _seed_customers(db: Database, churned: int = 12, active: int = 12) -> None:
    """Churned: ended contracts, stale invoices. Active: the opposite."""
    make_item(db)
    for index in range(churned + active):
        code = f"CUST-{index:02d}"
        make_customer(db, code=code, name=code, credit_limit_cents=100000)
        add_contract(db, ACTOR, f"K-{index:02d}", code, "2026-01-01")
        set_contract_line(db, ACTOR, f"K-{index:02d}", "SHT-Q", 100)
        if index < churned:
            set_contract_status(db, ACTOR, f"K-{index:02d}", "ended")
            issued, total, status = "2026-03-01", 8000, "overdue"
        else:
            set_contract_status(db, ACTOR, f"K-{index:02d}", "active")
            issued, total, status = "2027-05-15", 20000, "issued"
        # Raw insert: historical issued dates are not domain-creatable.
        with db.write():
            db.execute(
                "INSERT INTO invoices (code, customer_id, period_start, period_end,"
                " status, total_cents, issued_on, due_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    f"I-{index:02d}",
                    index + 1,
                    issued,
                    issued,
                    status,
                    total,
                    issued,
                    issued,
                    issued,
                ),
            )


def test_feature_extraction_and_labels(db: Database) -> None:
    _seed_customers(db, churned=2, active=2)
    make_customer(db, code="PAUSED-1", name="Paused")
    add_contract(db, ACTOR, "K-P", "PAUSED-1", "2026-06-01")
    set_contract_line(db, ACTOR, "K-P", "SHT-Q", 50)
    set_contract_status(db, ACTOR, "K-P", "active")
    set_contract_status(db, ACTOR, "K-P", "paused")
    rows = {row["customer_code"]: row for row in extract_features(db, "2027-06-01")}
    assert rows["CUST-00"]["label"] == 1
    assert rows["CUST-03"]["label"] == 0
    assert rows["PAUSED-1"]["label"] is None  # excluded, not forced
    assert rows["CUST-00"]["features"]["days_since_last_invoice"] > 400
    assert rows["CUST-03"]["features"]["days_since_last_invoice"] == 17
    assert rows["CUST-00"]["features"]["overdue_share_percent"] == 100.0
    assert rows["CUST-03"]["features"]["total_par"] == 100


def test_train_score_explain_round_trip(db: Database) -> None:
    _seed_customers(db)
    run = train_model(db, ACTOR, "CHURN-1", "churn", "2027-06-01")
    assert run["train_n"] + run["test_n"] == 24
    assert run["positive_n"] == 12
    assert run["metrics"]["test"]["auc"] == 1.0  # separable by construction
    assert run["metrics"]["explanation"]
    assert [row["code"] for row in list_model_runs(db)] == ["CHURN-1"]
    assert get_model_run(db, "CHURN-1")["features"][0] == "tenure_days"

    scores = score_customers(db, ACTOR, "CHURN-1")
    assert len(scores) == 24
    assert scores[0]["probability"] > scores[-1]["probability"]
    churned_codes = {f"CUST-{i:02d}" for i in range(12)}
    assert {row["customer_code"] for row in scores[:12]} == churned_codes
    high = list_scores(db, "CHURN-1", band="high")
    assert high and all(row["band"] == "high" for row in high)
    # Re-scoring replaces rather than duplicates.
    score_customers(db, ACTOR, "CHURN-1")
    assert len(list_scores(db, "CHURN-1", limit=100)) == 24

    explanation = explain_customer(db, "CHURN-1", "CUST-00")
    assert explanation["label"] == 1
    assert explanation["probability"] > 0.5
    assert explanation["contributions"]


def test_train_refuses_thin_data(db: Database) -> None:
    _seed_customers(db, churned=2, active=2)
    with pytest.raises(ValidationError, match="not enough labelled"):
        train_model(db, ACTOR, "CHURN-X", "churn", "2027-06-01")


def test_loss_target_labels(db: Database) -> None:
    _seed_customers(db, churned=0, active=3)
    # Raw piece + loss: declaring a loss needs a scanned piece history
    # the label definition does not care about.
    with db.write():
        db.execute(
            "INSERT INTO pieces (tag, item_id, customer_id, commissioned_on, created_at)"
            " VALUES ('TAG-1', 1, 1, '2026-01-01', '2026-01-01')"
        )
        db.execute(
            "INSERT INTO piece_losses (piece_id, customer_id, declared_on, status,"
            " actor, created_at) VALUES (1, 1, '2027-01-15', 'declared', ?, '2027-01-15')",
            (ACTOR,),
        )
    rows = {row["customer_code"]: row for row in extract_features(db, "2027-06-01", "loss")}
    assert rows["CUST-00"]["label"] == 1
    assert rows["CUST-01"]["label"] == 0
