"""Sampling plans: bands, accept numbers, exact OC probabilities."""

from __future__ import annotations

import pytest

from linenloop import sampling
from linenloop.errors import ValidationError


def test_sample_size_bands_and_small_lots() -> None:
    assert sampling.sample_size_for_lot(10) == 5
    assert sampling.sample_size_for_lot(3) == 3
    assert sampling.sample_size_for_lot(100) == 32
    assert sampling.sample_size_for_lot(1000) == 125
    assert sampling.sample_size_for_lot(999999) == 500
    with pytest.raises(ValidationError, match="positive"):
        sampling.sample_size_for_lot(0)


def test_plan_decision_boundary() -> None:
    plan = sampling.plan_for_lot(500, 250)
    assert plan.sample_size == 80
    assert plan.reject_number == plan.accept_number + 1
    assert plan.decide(plan.accept_number) == "accept"
    assert plan.decide(plan.reject_number) == "reject"
    with pytest.raises(ValidationError, match="exceeds the sample"):
        plan.decide(plan.sample_size + 1)
    with pytest.raises(ValidationError, match="AQL must be"):
        sampling.plan_for_lot(500, 123)


def test_tighter_aql_never_accepts_more() -> None:
    accepts = [sampling.plan_for_lot(1000, aql).accept_number for aql in sampling.AQL_LEVELS_BPS]
    assert accepts == sorted(accepts)
    assert accepts[0] < accepts[-1]


def test_probability_accept_exact_cases() -> None:
    plan = sampling.plan_for_lot(100, 250)
    assert sampling.probability_accept(plan, 0) == 1.0
    assert sampling.probability_accept(plan, 100) == 0.0
    rates = [sampling.probability_accept(plan, d) for d in (0, 5, 10, 20, 40)]
    assert rates == sorted(rates, reverse=True)
    with pytest.raises(ValidationError, match="between 0"):
        sampling.probability_accept(plan, 101)


def test_risks_and_oc_curve() -> None:
    plan = sampling.plan_for_lot(2000, 250)
    assert sampling.producer_risk(plan) <= 0.10
    assert sampling.consumer_risk(plan, 1000) < sampling.producer_risk(plan) + 0.05
    with pytest.raises(ValidationError, match="worse than the AQL"):
        sampling.consumer_risk(plan, 250)
    curve = sampling.oc_curve(plan, (0, 250, 1000, 5000))
    probabilities = [point["probability_accept"] for point in curve]
    assert probabilities[0] == 1.0
    assert probabilities == sorted(probabilities, reverse=True)
