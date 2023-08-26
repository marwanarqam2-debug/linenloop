"""Elasticity recovery from synthetic demand with known ground truth."""

from __future__ import annotations

import math
import random

import pytest

from conftest import ACTOR, make_customer, make_item
from linenloop.db import Database
from linenloop.elasticity import (
    estimate_for_item,
    estimate_supplied,
    fit_elasticity,
    get_elasticity_run,
    invoice_price_points,
    list_elasticity_runs,
    parse_price_points,
    predict_quantity,
    price_scenarios,
)
from linenloop.errors import ValidationError


def _demand(elasticity: float, noise: float = 0.0, seed: int = 7) -> list[tuple[int, int]]:
    """Quantity = 20000 * (price/100)^elasticity, optionally noised."""
    rng = random.Random(seed)
    points = []
    for price in (80, 90, 100, 110, 125, 140, 160, 185):
        quantity = 20000 * (price / 100) ** elasticity
        if noise:
            quantity *= math.exp(rng.gauss(0, noise))
        points.append((price, round(quantity)))
    return points


def test_parse_price_points() -> None:
    assert parse_price_points("100:500, 120:420") == [(100, 500), (120, 420)]
    with pytest.raises(ValidationError, match="price_cents:quantity"):
        parse_price_points("100-500")
    with pytest.raises(ValidationError, match="no points"):
        parse_price_points("")


def test_recovers_elastic_demand() -> None:
    result = fit_elasticity(_demand(-1.5, noise=0.02))
    assert result["elasticity"] == pytest.approx(-1.5, abs=0.1)
    assert result["verdict"] == "elastic"
    assert result["significant"] is True
    assert result["r_squared"] > 0.98
    assert result["ci_low"] < -1.5 < result["ci_high"]
    assert result["slope_se"] > 0


def test_recovers_inelastic_and_unit_demand() -> None:
    inelastic = fit_elasticity(_demand(-0.4, noise=0.01))
    assert inelastic["elasticity"] == pytest.approx(-0.4, abs=0.08)
    assert inelastic["verdict"] == "inelastic"
    unit = fit_elasticity(_demand(-1.0, noise=0.03))
    assert unit["elasticity"] == pytest.approx(-1.0, abs=0.1)
    assert unit["verdict"] == "unit_elastic"


def test_positive_slope_is_called_out() -> None:
    result = fit_elasticity(_demand(0.8, noise=0.01))
    assert result["verdict"] == "positive_slope"
    assert "price followed demand" in result["interpretation"]


def test_degenerate_inputs_fail_loudly() -> None:
    with pytest.raises(ValidationError, match="at least 3"):
        fit_elasticity([(100, 500), (120, 400)])
    with pytest.raises(ValidationError, match="never varies"):
        fit_elasticity([(100, 500), (100, 480), (100, 520)])
    with pytest.raises(ValidationError, match="positive"):
        fit_elasticity([(100, 500), (120, 0), (140, 300)])
    with pytest.raises(ValidationError, match="positive"):
        fit_elasticity([(0, 500), (120, 400), (140, 300)])


def test_noisy_points_are_not_significant() -> None:
    # Quantities unrelated to price: the fit must admit it.
    points = [(80, 1000), (90, 1300), (100, 900), (110, 1250), (125, 950), (140, 1200)]
    result = fit_elasticity(points)
    assert result["significant"] is False
    assert result["slope_p"] > 0.05


def test_invoice_points_group_by_unit_price(db: Database) -> None:
    make_customer(db)
    make_item(db)
    # Raw inserts: historical invoice lines at controlled unit prices
    # are not producible through delivery-driven invoice generation.
    with db.write():
        for index, (price, quantity) in enumerate(_demand(-1.2)):
            db.execute(
                "INSERT INTO invoices (code, customer_id, period_start, period_end,"
                " status, total_cents, issued_on, created_at)"
                " VALUES (?, 1, '2027-01-01', '2027-01-31', 'issued', ?, '2027-01-31',"
                " '2027-01-31')",
                (f"I-{index}", price * quantity),
            )
            db.execute(
                "INSERT INTO invoice_lines (invoice_id, item_id, description, quantity,"
                " unit_cents, amount_cents) VALUES (?, 1, 'sheet', ?, ?, ?)",
                (index + 1, quantity, price, price * quantity),
            )
    points = invoice_price_points(db, "SHT-Q")
    assert points == _demand(-1.2)
    result = estimate_for_item(db, ACTOR, "EL-1", "SHT-Q")
    assert result["elasticity"] == pytest.approx(-1.2, abs=0.05)
    assert result["item_code"] == "SHT-Q"
    assert get_elasticity_run(db, "EL-1")["source"] == "invoice_lines"
    assert [row["code"] for row in list_elasticity_runs(db)] == ["EL-1"]


def test_supplied_run_and_price_scenarios(db: Database) -> None:
    text = ",".join(f"{price}:{qty}" for price, qty in _demand(-1.5))
    result = estimate_supplied(db, ACTOR, "EL-2", text)
    assert result["significant"] is True
    run = get_elasticity_run(db, "EL-2")
    # At the 100-cent reference price the fitted quantity is ~20000.
    assert predict_quantity(run, 100) == pytest.approx(20000, rel=0.02)
    scenarios = price_scenarios(db, "EL-2", [80, 100, 160])
    quantities = [row["predicted_quantity"] for row in scenarios]
    assert quantities[0] > quantities[1] > quantities[2]
    # Elastic demand: the lowest candidate price maximises revenue.
    assert scenarios[0]["revenue_maximising"] is True
    with pytest.raises(ValidationError, match="candidate price"):
        price_scenarios(db, "EL-2", [])


def test_wider_confidence_widens_interval() -> None:
    points = _demand(-1.5, noise=0.05)
    narrow = fit_elasticity(points, confidence=0.80)
    wide = fit_elasticity(points, confidence=0.99)
    assert wide["ci_low"] < narrow["ci_low"] < narrow["ci_high"] < wide["ci_high"]
